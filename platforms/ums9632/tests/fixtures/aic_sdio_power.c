/* The AIC8800 driver wakes its chip before it sends and lets it sleep when nothing is left to do: production functions of
 * aicwf_sdio.c around a chip that can miss the request, confirm it late or never (mute: it wakes all the same), or not be there at all. What goes to a
 * chip that sleeps is lost: the chip here ends the program for it. See aic_kernel.h. */
#include "aic_kernel.h"
#define CONFIG_SDIO_PWRCTRL
#define SDIO_SLEEP_ST 0
#define SDIO_ACTIVE_ST 1
#define DATA_FLOW_CTRL_THRESH 2
enum { BUS_DOWN_ST, BUS_UP_ST, BUS_HOLD_ST };
enum { PRODUCT_ID_AIC8801, PRODUCT_ID_AIC8800DC, PRODUCT_ID_AIC8800DW, PRODUCT_ID_AIC8800D80, PRODUCT_ID_AIC8800D80X2, CHIPS };
#define sdio_err(...) quiet(__VA_ARGS__)
#define sdio_dbg(...) quiet(__VA_ARGS__)
#define sdio_info(...) quiet(__VA_ARGS__)
#define txrx_err(...) quiet(__VA_ARGS__)
#define dev_err_ratelimited(d, ...) quiet(__VA_ARGS__)
static int told; static char said[80]; static int tell(const char *f) { told++; snprintf(said, sizeof said, "%s", f); return 0; }
#define dev_warn(d, ...) tell(__VA_ARGS__)
#define dev_info(d, ...) tell(__VA_ARGS__)
struct semaphore { int held; }; struct frame_queue { int n; };
static void down(struct semaphore *s) { if (s->held) DIE("waits for itself"); s->held = 1; } static int down_interruptible(struct semaphore *s) { down(s); return 0; } static void up(struct semaphore *s) { if (!s->held) DIE("given back twice"); s->held = 0; }
struct completion { int done; }; static void complete(struct completion *c) { c->done++; }
struct aicwf_bus { int state; struct completion bustx_trgg; };
struct rwnx_hw { int is_p2p_alive, is_p2p_connected; };
struct aicwf_tx_priv { atomic_t tx_pktcnt, aggr_count, txctl_wanted; bool cmd_txstate; int fw_avail_bufcnt; struct semaphore txctl_sema; int cmd_txdone_wait; struct frame_queue txq; void *tx_pipe; };
struct aicwf_rx_priv { atomic_t rx_cnt; };
struct aic_sdio_dev { struct aicwf_bus *bus_if; struct rwnx_hw *rwnx_hw; void *dev; int chipid; u32 state; uint active_duration; struct { int wakeup_reg, sleep_reg; } sdio_reg; struct { u32 queue_sz; } cmd_mgr;
	struct aicwf_tx_priv *tx_priv; struct aicwf_rx_priv *rx_priv; struct semaphore pwrctl_wakeup_sema; spinlock_t pwrctl_lock; struct timer_list timer; };
#define waitqueue_active(w) 0
#define wake_up(w) do { } while (0)
#define aicwf_is_framequeue_empty(q) (!(q)->n)
#define aicwf_txpipe_error(p) 0
#define aicwf_txpipe_busy(p) 0
#define aicwf_txpipe_drain(p) 0
static uint8_t scanning;

/* ---- the chip ---- */
enum { WAKEUP = 9, SLEEP = 8 };
static struct { bool awake, mute; int missed, slow, no_write, no_read; int asked, commands, frames; } chip = { .awake = false };	/* missed, no_...: that many times; slow: reads until it confirms */
static struct aicwf_bus bus = { .state = BUS_UP_ST }; static struct rwnx_hw hw; static struct aicwf_tx_priv tx; static struct aicwf_rx_priv rx; static struct aic_sdio_dev dev;
static long passed;	/* microseconds */
static bool pending; static int left; static void (*while_asleep)(void);
static int aicwf_sdio_writeb(struct aic_sdio_dev *s, uint r, u8 v)
{
	(void)s; if (locks) DIE("sleeps with a lock held");
	if (chip.no_write && chip.no_write--) return -EIO;
	if (r != WAKEUP) DIE("another register");
	if (v & 1) { IS(v, dev.chipid >= PRODUCT_ID_AIC8800D80 ? 0x11 : 1, "this chip's own request"); chip.asked++; pending = true; left = chip.missed && chip.missed-- ? 1 << 30 : chip.slow; if (chip.mute) { chip.awake = true; left = 1 << 30; } }
	else if (v == 2) { if (dev.cmd_mgr.queue_sz) DIE("put to sleep while a command waits for its answer"); chip.awake = false; }
	return 0;
}
static int aicwf_sdio_readb(struct aic_sdio_dev *s, uint r, u8 *v)
{
	(void)s; (void)r; if (chip.no_read && chip.no_read--) return -EIO;
	if (pending && !left--) { pending = false; chip.awake = true; }
	*v = pending; return 0;
}
static int aicwf_sdio_func2_writeb(struct aic_sdio_dev *s, uint r, u8 v) { return aicwf_sdio_writeb(s, r, v); }
static int aicwf_sdio_func2_readb(struct aic_sdio_dev *s, uint r, u8 *v) { (void)s; (void)r; *v = 0; return 0; }
static void udelay(int n) { passed += n; } static void msleep(int n) { void (*f)(void) = while_asleep; passed += n * 1000L; while_asleep = NULL; if (f) f(); }
static int aicwf_sdio_tx_msg(struct aic_sdio_dev *s) { if (!chip.awake) DIE("a command for a chip that sleeps"); chip.commands++; s->tx_priv->cmd_txstate = false; return 0; }
static int aicwf_sdio_flow_ctrl(struct aic_sdio_dev *s) { (void)s; if (!chip.awake) DIE("asks a chip that sleeps"); return 40; }
static int aicwf_sdio_send(struct aicwf_tx_priv *t, u8 now) { (void)now; if (!chip.awake) DIE("a frame for a chip that sleeps"); chip.frames++; t->txq.n--; t->tx_pktcnt.counter--; return 0; }
static int aicwf_sdio_aggr_send(struct aicwf_tx_priv *t) { (void)t; return 0; }
void aicwf_sdio_pwrctl_timer(struct aic_sdio_dev *sdiodev, uint duration);
static int wake_confirmed;	/* a parameter of the module */
/* PRODUCTION: power */

static void setup(void) { dev = (struct aic_sdio_dev){ .bus_if = &bus, .rwnx_hw = &hw, .chipid = PRODUCT_ID_AIC8800D80X2, .state = SDIO_SLEEP_ST, .active_duration = 30, .sdio_reg = { WAKEUP, SLEEP }, .tx_priv = &tx, .rx_priv = &rx }; timer_setup(&dev.timer, (void (*)(struct timer_list *))abort, 0); }
static void command(void) { tx.cmd_txstate = true; dev.cmd_mgr.queue_sz = 1; } static void frames(int n) { tx.txq.n += n; tx.tx_pktcnt.counter += n; }
static void free_again(void) { IS(dev.pwrctl_wakeup_sema.held, 0, "the power lock"); IS(tx.txctl_sema.held, 0, "the send lock"); }
static void asleep(void) { IS(dev.state, SDIO_SLEEP_ST, "the driver knows that it sleeps"); IS(dev.timer.pending, 0, "and does not wait to put it to sleep"); free_again(); }
static void awake(void) { IS(chip.awake, 1, "the chip is awake"); IS(dev.state, SDIO_ACTIVE_ST, "the driver knows"); IS(dev.timer.pending, 1, "and will let it sleep"); free_again(); }

static void confirmed_before(void) { IS(aicwf_sdio_pwr_stctl(&dev, SDIO_ACTIVE_ST), 0, "woken once"); aicwf_sdio_pwr_stctl(&dev, SDIO_SLEEP_ST); asleep(); chip.asked = 0; passed = 0; }

#define CASE(name) static void name(void)
CASE(wakes_and_sleeps)
{
	for (int c = 0; c < CHIPS; c++) { dev.chipid = c; chip.slow = c * 10; IS(aicwf_sdio_pwr_stctl(&dev, SDIO_ACTIVE_ST), 0, "woken"); awake(); IS(chip.asked, 2 * c + 1, "asked once"); IS(aicwf_sdio_pwr_stctl(&dev, SDIO_ACTIVE_ST), 0, "again"); IS(chip.asked, 2 * c + 1, "nothing to ask");
		IS(aicwf_sdio_pwr_stctl(&dev, SDIO_SLEEP_ST), 0, "to sleep"); IS(chip.awake, 0, "it does"); asleep(); command(); aicwf_sdio_tx_process(&dev); IS(chip.commands, c + 1, "sent"); dev.cmd_mgr.queue_sz = 0; aicwf_sdio_pwr_stctl(&dev, SDIO_SLEEP_ST); asleep(); }
}
CASE(a_request_that_cannot_be_written) { chip.no_write = 1; IS(aicwf_sdio_pwr_stctl(&dev, SDIO_ACTIVE_ST), -EIO, "says so"); asleep(); IS(aicwf_sdio_pwr_stctl(&dev, SDIO_ACTIVE_ST), 0, "the next one asks again"); awake(); }
CASE(a_request_that_is_not_confirmed) { chip.missed = 1; IS(aicwf_sdio_pwr_stctl(&dev, SDIO_ACTIVE_ST), -ETIMEDOUT, "says so"); IS(passed <= 20000, 1, "soon"); asleep(); IS(aicwf_sdio_pwr_stctl(&dev, SDIO_ACTIVE_ST), 0, "the next one asks again"); awake(); }
CASE(a_confirmation_that_cannot_be_read) { chip.no_read = 3; IS(aicwf_sdio_pwr_stctl(&dev, SDIO_ACTIVE_ST), 0, "read again"); awake(); aicwf_sdio_pwr_stctl(&dev, SDIO_SLEEP_ST); chip.no_read = 50; IS(aicwf_sdio_pwr_stctl(&dev, SDIO_ACTIVE_ST), -EIO, "not at all"); asleep(); }
CASE(sent_after_a_missed_request)	/* nobody else comes back for a command, and without an answer the firmware counts as dead */
{
	chip.missed = 1; command(); aicwf_sdio_tx_process(&dev); IS(chip.commands, 1, "sent"); awake(); dev.cmd_mgr.queue_sz = 0; aicwf_sdio_pwr_stctl(&dev, SDIO_SLEEP_ST);
	chip.no_write = 2; frames(3); aicwf_sdio_tx_process(&dev); IS(chip.frames, 3, "frames, too"); awake();
}
CASE(nothing_for_a_chip_that_does_not_wake)
{
	confirmed_before(); chip.missed = 1000; command(); frames(3); aicwf_sdio_tx_process(&dev); IS(passed <= 500000, 1, "given up in time"); IS(chip.asked > 1 && chip.asked < 10, 1, "after a few requests"); asleep(); IS(tx.cmd_txstate, 1, "the command stays"); IS(tx.txq.n, 3, "the frames, too");
	for (int n = 0; n < 9; n++) aicwf_sdio_tx_process(&dev);
	asleep(); IS(tx.txq.n, 3, "however often"); IS(told, 0, "no word of a chip that never confirms"); IS(wake_confirmed, 1, "it has confirmed before"); chip.missed = 0; aicwf_sdio_tx_process(&dev); IS(chip.commands, 1, "sent at the next occasion"); IS(chip.frames, 3, "all"); awake();
}
CASE(sent_when_the_chip_wakes_late)	/* for the interrupt thread, which asks every 100 ms; nothing else starts the send thread for a lone command */
{
	confirmed_before(); chip.missed = 5; command(); aicwf_sdio_tx_process(&dev); IS(chip.commands, 0, "given up"); asleep(); IS(bus.bustx_trgg.done, 0, "nothing to do for it yet");
	IS(aicwf_sdio_pwr_stctl(&dev, SDIO_ACTIVE_ST), 0, "awake at last"); IS(bus.bustx_trgg.done, 1, "it is started again"); bus.bustx_trgg.done = 0; aicwf_sdio_tx_process(&dev); IS(chip.commands, 1, "sent"); awake(); dev.cmd_mgr.queue_sz = 0; aicwf_sdio_pwr_stctl(&dev, SDIO_SLEEP_ST);
	frames(2); aicwf_sdio_pwr_stctl(&dev, SDIO_ACTIVE_ST); IS(bus.bustx_trgg.done, 1, "for frames, too"); aicwf_sdio_tx_process(&dev); bus.bustx_trgg.done = 0; aicwf_sdio_pwr_stctl(&dev, SDIO_SLEEP_ST); asleep(); aicwf_sdio_pwr_stctl(&dev, SDIO_ACTIVE_ST); IS(bus.bustx_trgg.done, 0, "but not for nothing"); awake();
}
CASE(a_chip_that_never_confirms)	/* it did work with the driver as it was, which never waited for it */
{
	IS(wake_confirmed, 0, "not known yet"); chip.mute = true; command(); frames(3); aicwf_sdio_tx_process(&dev); IS(chip.commands, 1, "sent all the same"); IS(chip.frames, 3, "frames, too"); IS(chip.asked, 5, "after five requests"); IS(passed >= 80000 && passed <= 200000, 1, "which take their time"); awake();
	IS(told, 1, "the log says so"); IS(strncmp(said, "SDIO wake never confirmed", 25), 0, "in these words"); IS(wake_confirmed, -1, "and the report can read it");
	for (int n = 2; n < 30; n++) {
		dev.cmd_mgr.queue_sz = 0; aicwf_sdio_pwr_stctl(&dev, SDIO_SLEEP_ST); IS(chip.awake, 0, "it does sleep"); asleep(); chip.asked = 0; passed = 0;
		command(); aicwf_sdio_tx_process(&dev); IS(chip.commands, n, "sent"); IS(chip.asked, 1, "after one request"); IS(passed <= 20000, 1, "as soon as before"); awake();
	}
	dev.cmd_mgr.queue_sz = 0; aicwf_sdio_pwr_stctl(&dev, SDIO_SLEEP_ST); bus.bustx_trgg.done = 0; frames(1); IS(aicwf_sdio_pwr_stctl(&dev, SDIO_ACTIVE_ST), 0, "woken for the interrupt thread"); IS(bus.bustx_trgg.done, 1, "which starts the send thread");
	aicwf_sdio_tx_process(&dev); aicwf_sdio_pwr_stctl(&dev, SDIO_SLEEP_ST); IS(told, 1, "said once"); IS(wake_confirmed, -1, "and still known"); asleep();
	chip.no_read = 50; IS(aicwf_sdio_pwr_stctl(&dev, SDIO_ACTIVE_ST), -EIO, "off the bus it is not taken for awake"); asleep(); IS(wake_confirmed, -1, "which says nothing new of it");
	chip.mute = false; confirmed_before(); IS(told, 2, "a late confirmation is told"); IS(wake_confirmed, 1, "and known"); IS(strcmp(said, "SDIO wake confirmed after all\n"), 0, "in these words"); chip.missed = 1000; command(); aicwf_sdio_tx_process(&dev); IS(tx.cmd_txstate, 1, "it can confirm: nothing goes before it does"); asleep(); IS(told, 2, "said once");
}
CASE(a_chip_that_is_not_on_the_bus)	/* no sign of one that never confirms */
{
	chip.no_write = 1000; command(); for (int n = 0; n < 9; n++) aicwf_sdio_tx_process(&dev); asleep(); chip.no_write = 0;
	chip.no_read = 100000; for (int n = 0; n < 9; n++) aicwf_sdio_tx_process(&dev); asleep(); IS(tx.cmd_txstate, 1, "nothing was sent"); IS(told, 0, "nor said"); IS(wake_confirmed, 0, "nor is anything known of it");
	chip.no_read = 0; chip.missed = 1; IS(aicwf_sdio_pwr_stctl(&dev, SDIO_ACTIVE_ST), -ETIMEDOUT, "none of that counts as unconfirmed"); asleep();
	aicwf_sdio_tx_process(&dev); IS(chip.commands, 1, "sent once it is there"); awake(); IS(told, 0, "as usual");
}
static void bus_rests(void) { bus.state = BUS_HOLD_ST; }
CASE(the_bus_goes_meanwhile) { chip.missed = 1000; while_asleep = bus_rests; command(); aicwf_sdio_tx_process(&dev); IS(chip.asked, 1, "not asked again"); asleep(); IS(tx.cmd_txstate, 1, "nothing was sent"); }
CASE(awake_while_a_command_waits)
{
	for (int c = 0; c < CHIPS; c++) { dev.chipid = c; command(); aicwf_sdio_tx_process(&dev); timer_delete(&dev.timer); IS(aicwf_sdio_pwr_stctl(&dev, SDIO_SLEEP_ST), 0, "not yet"); awake(); dev.cmd_mgr.queue_sz = 0; aicwf_sdio_pwr_stctl(&dev, SDIO_SLEEP_ST); IS(chip.awake, 0, "answered: now it sleeps"); asleep(); }
}
#define ONE(n) { #n, n }
static const struct { const char *name; void (*run)(void); } cases[] = { ONE(wakes_and_sleeps), ONE(a_request_that_cannot_be_written), ONE(a_request_that_is_not_confirmed), ONE(a_confirmation_that_cannot_be_read), ONE(sent_after_a_missed_request), ONE(nothing_for_a_chip_that_does_not_wake), ONE(sent_when_the_chip_wakes_late),
	ONE(a_chip_that_never_confirms), ONE(a_chip_that_is_not_on_the_bus),
	ONE(the_bus_goes_meanwhile), ONE(awake_while_a_command_waits) };
int main(int c, char **v)
{
	if (c != 2) return 2;
	setup();
	for (unsigned i = 0; i < ARRAY_SIZE(cases); i++) if (!strcmp(cases[i].name, v[1])) { cases[i].run(); return 0; }
	return 2;
}
