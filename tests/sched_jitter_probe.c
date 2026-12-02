/* Scheduling jitter probe for kernel acceptance rounds (docs/KERNEL-PREEMPT-LAZY.zh-CN.md); no kernel tracer.
 * The MU300 kernels have no timerlat/osnoise/wakeup tracer, so this measures from user space what those would:
 * one thread per CPU, pinned, sleeps to absolute deadlines with clock_nanosleep(CLOCK_MONOTONIC) and records how
 * long after each deadline it actually ran. That delay is the timer interrupt plus the wakeup plus however long
 * the CPU's current task kept running before the scheduler let this one in - the part the preemption model sets.
 * SCHED_OTHER threads (the default) see the lazy model defer a wakeup to the next tick; -p N (SCHED_FIFO) threads
 * are preempted in immediately by every preemptible model, and on PREEMPT_NONE only at the next preemption point.
 * A deadline the thread already missed by a whole interval is skipped and counted, not caught up in a burst.
 *
 * Build: aarch64-linux-gnu-gcc -static -O2 -pthread -Wall -Wextra -o sched-jitter sched_jitter_probe.c
 * usage: sched-jitter [-d SECONDS] [-i INTERVAL_US] [-c CPULIST] [-p FIFO_PRIORITY] [-l LABEL]
 *   defaults: 60 s, 1000 us, every CPU this process may run on, SCHED_OTHER, label "run"
 * Output: one JSON line per CPU and one for all CPUs together (stdout); exit 1 when a CPU could not be measured.
 * Root is needed for -p; mlockall is tried and its failure ignored. Nothing is written anywhere; all memory and
 * threads go with the process.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/utsname.h>
#include <time.h>
#include <unistd.h>

#define BUCKETS 20000 /* 1 us each, 0..19999 us; later wakeups count as overflow (max_us stays exact) */

struct stats {
    uint64_t samples, missed, overflow, sum_ns, min_ns, max_ns, over_1ms, over_4ms;
    uint32_t *hist;
};

struct worker {
    pthread_t thread;
    int cpu, error;
    struct stats s;
};

static uint64_t interval_ns = 1000000, duration_ns = 60000000000ull, start_ns;
static int fifo_priority;

static uint64_t now_ns(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000000ull + (uint64_t)t.tv_nsec;
}

static void *measure(void *arg)
{
    struct worker *w = arg;
    cpu_set_t set;
    CPU_ZERO(&set);
    CPU_SET(w->cpu, &set);
    if ((w->error = pthread_setaffinity_np(pthread_self(), sizeof(set), &set)))
        return NULL;
    if (fifo_priority) {
        struct sched_param p = { .sched_priority = fifo_priority };
        if ((w->error = pthread_setschedparam(pthread_self(), SCHED_FIFO, &p)))
            return NULL;
    }
    uint64_t next = start_ns, end = start_ns + duration_ns;
    for (;;) {
        next += interval_ns;
        if (next > end)
            break;
        struct timespec t = { (time_t)(next / 1000000000ull), (long)(next % 1000000000ull) };
        int r;
        while ((r = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &t, NULL)) == EINTR)
            ;
        if (r) {
            w->error = r;
            return NULL;
        }
        uint64_t now = now_ns(), late = now > next ? now - next : 0;
        struct stats *s = &w->s;
        s->samples++;
        s->sum_ns += late;
        if (late < s->min_ns)
            s->min_ns = late;
        if (late > s->max_ns)
            s->max_ns = late;
        if (late >= 1000000)
            s->over_1ms++;
        if (late >= 4000000)
            s->over_4ms++;
        if (late / 1000 < BUCKETS)
            s->hist[late / 1000]++;
        else
            s->overflow++;
        while (next + interval_ns <= now) {
            next += interval_ns;
            s->missed++;
        }
    }
    return NULL;
}

/* smallest bucket (us) holding the q-th fraction of the samples; BUCKETS means "in the overflow" */
static long percentile(const struct stats *s, double q)
{
    if (!s->samples)
        return -1;
    uint64_t want = (uint64_t)(q * (double)s->samples + 0.999999999), seen = 0;
    if (want < 1)
        want = 1;
    for (long us = 0; us < BUCKETS; us++) {
        seen += s->hist[us];
        if (seen >= want)
            return us;
    }
    return BUCKETS;
}

static void json_string(const char *text)
{
    putchar('"');
    for (const unsigned char *c = (const unsigned char *)text; *c; c++) {
        if (*c == '"' || *c == '\\')
            printf("\\%c", *c);
        else if (*c < 0x20)
            printf("\\u%04x", *c);
        else
            putchar(*c);
    }
    putchar('"');
}

/* the running dynamic preemption mode, "(lazy)" in /sys/kernel/debug/sched/preempt; empty without that file */
static void preempt_mode(char *out, size_t size)
{
    char line[128] = "";
    out[0] = 0;
    FILE *f = fopen("/sys/kernel/debug/sched/preempt", "r");
    if (!f)
        return;
    if (fgets(line, sizeof(line), f)) {
        char *open = strchr(line, '('), *close = open ? strchr(open, ')') : NULL;
        if (open && close && (size_t)(close - open) <= size)
            snprintf(out, size, "%.*s", (int)(close - open - 1), open + 1);
    }
    fclose(f);
}

static void report(const char *label, const char *kernel, const char *mode, int cpu, const struct stats *s)
{
    printf("{\"label\":");
    json_string(label);
    printf(",\"kernel\":");
    json_string(kernel);
    printf(",\"preempt\":");
    json_string(mode[0] ? mode : "static");
    if (cpu < 0)
        printf(",\"cpu\":\"all\"");
    else
        printf(",\"cpu\":%d", cpu);
    printf(",\"policy\":\"%s\",\"interval_us\":%llu,\"samples\":%llu,\"missed\":%llu", fifo_priority ? "fifo" : "other",
           (unsigned long long)(interval_ns / 1000), (unsigned long long)s->samples, (unsigned long long)s->missed);
    if (s->samples)
        printf(",\"min_us\":%.1f,\"avg_us\":%.1f,\"p50_us\":%ld,\"p99_us\":%ld,\"p999_us\":%ld,\"max_us\":%.1f",
               s->min_ns / 1000.0, (double)s->sum_ns / (double)s->samples / 1000.0, percentile(s, 0.50),
               percentile(s, 0.99), percentile(s, 0.999), s->max_ns / 1000.0);
    printf(",\"over_1ms\":%llu,\"over_4ms\":%llu,\"over_20ms\":%llu}\n", (unsigned long long)s->over_1ms,
           (unsigned long long)s->over_4ms, (unsigned long long)s->overflow);
}

static int parse_cpus(const char *list, cpu_set_t *set)
{
    CPU_ZERO(set);
    const char *p = list;
    while (*p) {
        char *end;
        long a = strtol(p, &end, 10), b = a;
        if (end == p || a < 0 || a >= CPU_SETSIZE)
            return -1;
        if (*end == '-') {
            p = end + 1;
            b = strtol(p, &end, 10);
            if (end == p || b < a || b >= CPU_SETSIZE)
                return -1;
        }
        for (long c = a; c <= b; c++)
            CPU_SET(c, set);
        if (*end == ',')
            end++;
        else if (*end)
            return -1;
        p = end;
    }
    return CPU_COUNT(set) ? 0 : -1;
}

static void usage(const char *self)
{
    fprintf(stderr, "usage: %s [-d SECONDS] [-i INTERVAL_US] [-c CPULIST] [-p FIFO_PRIORITY] [-l LABEL]\n", self);
    exit(2);
}

int main(int argc, char **argv)
{
    const char *label = "run";
    cpu_set_t cpus;
    if (sched_getaffinity(0, sizeof(cpus), &cpus))
        return perror("sched_getaffinity"), 1;
    int opt;
    while ((opt = getopt(argc, argv, "d:i:c:p:l:")) != -1) {
        char *end;
        double seconds;
        long value;
        switch (opt) {
        case 'd':
            seconds = strtod(optarg, &end);
            if (*end || !(seconds >= 0.1 && seconds <= 86400))
                usage(argv[0]);
            duration_ns = (uint64_t)(seconds * 1e9);
            break;
        case 'i':
            value = strtol(optarg, &end, 10);
            if (*end || value < 50 || value > 1000000)
                usage(argv[0]);
            interval_ns = (uint64_t)value * 1000;
            break;
        case 'c':
            if (parse_cpus(optarg, &cpus))
                usage(argv[0]);
            break;
        case 'p':
            value = strtol(optarg, &end, 10);
            if (*end || value < 1 || value > 99)
                usage(argv[0]);
            fifo_priority = (int)value;
            break;
        case 'l':
            label = optarg;
            break;
        default:
            usage(argv[0]);
        }
    }
    if (optind != argc)
        usage(argv[0]);

    struct utsname u;
    char kernel[sizeof(u.release) + sizeof(u.version) + 2] = "", mode[32];
    if (!uname(&u))
        snprintf(kernel, sizeof(kernel), "%s %s", u.release, u.version);
    preempt_mode(mode, sizeof(mode));

    int count = CPU_COUNT(&cpus), n = 0, failed = 0;
    struct worker *workers = calloc((size_t)count, sizeof(*workers));
    if (!workers)
        return perror("calloc"), 1;
    for (int cpu = 0; cpu < CPU_SETSIZE && n < count; cpu++) {
        if (!CPU_ISSET(cpu, &cpus))
            continue;
        workers[n].cpu = cpu;
        workers[n].s.min_ns = UINT64_MAX;
        /* touched now, so recording never page-faults */
        if (!(workers[n].s.hist = calloc(BUCKETS, sizeof(uint32_t))))
            return perror("calloc"), 1;
        memset(workers[n].s.hist, 0, BUCKETS * sizeof(uint32_t));
        n++;
    }
    /* small stacks: mlockall(MCL_FUTURE) would otherwise pin the default 8 MiB stack of every thread */
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    pthread_attr_setstacksize(&attr, 256 << 10);
    mlockall(MCL_CURRENT | MCL_FUTURE);
    start_ns = now_ns() + 200000000ull; /* every thread starts on the same deadline */
    for (int i = 0; i < n; i++)
        if ((errno = pthread_create(&workers[i].thread, &attr, measure, &workers[i]))) {
            workers[i].error = errno;
            workers[i].thread = 0;
        }
    struct stats all = { .min_ns = UINT64_MAX, .hist = calloc(BUCKETS, sizeof(uint32_t)) };
    if (!all.hist)
        return perror("calloc"), 1;
    for (int i = 0; i < n; i++) {
        struct worker *w = &workers[i];
        if (w->thread)
            pthread_join(w->thread, NULL);
        if (w->error) {
            failed = 1;
            printf("{\"label\":");
            json_string(label);
            printf(",\"cpu\":%d,\"error\":", w->cpu);
            json_string(strerror(w->error));
            printf("}\n");
            continue;
        }
        report(label, kernel, mode, w->cpu, &w->s);
        all.samples += w->s.samples;
        all.missed += w->s.missed;
        all.overflow += w->s.overflow;
        all.sum_ns += w->s.sum_ns;
        all.over_1ms += w->s.over_1ms;
        all.over_4ms += w->s.over_4ms;
        if (w->s.min_ns < all.min_ns)
            all.min_ns = w->s.min_ns;
        if (w->s.max_ns > all.max_ns)
            all.max_ns = w->s.max_ns;
        for (int b = 0; b < BUCKETS; b++)
            all.hist[b] += w->s.hist[b];
    }
    report(label, kernel, mode, -1, &all);
    return failed;
}
