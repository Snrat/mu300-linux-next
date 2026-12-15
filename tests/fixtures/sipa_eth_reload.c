/* Run the production sipa_eth probe/remove/init/exit through driver bind,
 * unbind, rmmod and insmod. The host model keeps what the kernel keeps across
 * those steps (the platform device with its platform_data, sysfs files and
 * debugfs entries) and frees what devres and free_netdev() free, so ASan
 * reports any later access to memory of an earlier binding. */
#include <assert.h>
#include <errno.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>

typedef uint32_t u32;
typedef int32_t s32;
#define CONFIG_DEBUG_FS 1
#define __init
#define __exit
#define IFNAMSIZ 16
#define HZ 100
#define GFP_KERNEL 0
#define PAGE_SIZE 4096
#define DEV_ON 1
#define DEV_OFF 0
#define SIPA_ETH_IFACE_PREF "sipa_eth"
#define ARPHRD_RAWIP 519
#define ARPHRD_NONE 0xfffe
#define IFF_BROADCAST 0x2
#define IFF_NOARP 0x80
#define IFF_MULTICAST 0x1000
#define NETIF_F_SG 0x1u
#define NETIF_F_IP_CSUM 0x2u
#define NETIF_F_IPV6_CSUM 0x4u
#define NETIF_F_RXCSUM 0x8u
#define NET_NAME_UNKNOWN 0
#define unlikely(x) (x)
#define likely(x) (x)
#define pr_err(...) ((void)0)
#define pr_info(...) ((void)0)
#define pr_debug(...) ((void)0)
#define spin_lock_init(lock) ((void)(lock))
#define ERR_PTR(error) ((void *)(intptr_t)(error))
#define IS_ERR(ptr) ((uintptr_t)(ptr) >= (uintptr_t)-4095)
#define IS_ERR_OR_NULL(ptr) (!(ptr) || IS_ERR(ptr))
/* glibc 2.38+ declares strlcpy(); keep the kernel semantics local. */
#define strlcpy fixture_strlcpy
#define strscpy fixture_strscpy
#define scnprintf snprintf
#define kstrtou32(text, base, result) fixture_kstrtoul((text), (base), (void *)(result), 4)
#define kstrtoint(text, base, result) fixture_kstrtoul((text), (base), (void *)(result), 4)
#define kstrtoul(text, base, result) fixture_kstrtoul((text), (base), (void *)(result), sizeof(unsigned long))

/* Name the violated reload rule; the test matches the tag. */
#define require(cond, tag) do { if (!(cond)) { \
	fprintf(stderr, "reload rule [%s] violated: %s\n", tag, #cond); abort(); } } while (0)

static size_t __attribute__((unused)) fixture_strlcpy(char *dst, const char *src, size_t size)
{
	size_t len = strlen(src), copy = len >= size ? size - 1 : len;

	memcpy(dst, src, copy);
	dst[copy] = 0;
	return len;
}

static long __attribute__((unused)) fixture_strscpy(char *dst, const char *src, size_t size)
{
	fixture_strlcpy(dst, src, size);
	return strlen(dst);
}

static int __attribute__((unused)) fixture_kstrtoul(const char *text, unsigned int base, void *result, size_t size)
{
	char *end;
	unsigned long value = strtoul(text, &end, base);

	if (end == text)
		return -EINVAL;
	if (size == sizeof(unsigned long))
		*(unsigned long *)result = value;
	else
		*(u32 *)result = (u32)value;
	return 0;
}

struct module { int unused; };
static struct module this_module;
#define THIS_MODULE (&this_module)

/* Pro attribute owners. */
struct sipa_plat_drv_cfg { struct { unsigned long bytes_threshold; } ul_threshold; };
struct sipa_vip_attrs { int vip_enable; };
static struct sipa_plat_drv_cfg ipa_cfg;
static struct sipa_vip_attrs vip_attrs;
#define SIPA_MBPS2BYTES(val) ((unsigned long)(val) * 125000)
#define SIPA_BYTES2MBPS(val) ((unsigned long)(val) / 125000)
static struct sipa_plat_drv_cfg __attribute__((unused)) *sipa_get_ctrl_pointer(void) { return &ipa_cfg; }
static struct sipa_vip_attrs __attribute__((unused)) *sipa_eth_vip_attrs(void) { return &vip_attrs; }

/* sysfs: the files of the device's kobject outlive the driver module. */
struct attribute { const char *name; };
struct attribute_group { const char *name; struct attribute **attrs; };
struct device;
struct device_attribute {
	struct attribute attr;
	ssize_t (*show)(struct device *, struct device_attribute *, char *);
	ssize_t (*store)(struct device *, struct device_attribute *, const char *, size_t);
};
#define DEVICE_ATTR_RW(_name) struct device_attribute dev_attr_##_name = \
	{ .attr = { .name = #_name }, .show = _name##_show, .store = _name##_store }
#define MAX_FILES 8
struct kobject { struct attribute *files[MAX_FILES]; };

struct device_node { int alias, netid, term; };
struct devres { void *data; struct devres *next; };
struct device {
	struct kobject kobj;
	struct device_node *of_node;
	void *platform_data;
	void *driver_data;
	struct devres *devres;
	bool bound;
};
struct platform_device { struct device dev; };
struct of_device_id { char compatible[128]; };
struct platform_driver {
	int (*probe)(struct platform_device *);
	void (*remove)(struct platform_device *);
	struct { struct module *owner; const char *name; const struct of_device_id *of_match_table; } driver;
};

struct net_device_stats {
	unsigned long rx_bytes, rx_packets, rx_errors, rx_dropped;
	unsigned long tx_bytes, tx_packets, tx_errors, tx_dropped;
};
struct net_device_ops { int unused; };
enum { NETREG_UNINITIALIZED, NETREG_REGISTERED, NETREG_UNREGISTERED };
struct net_device {
	char name[IFNAMSIZ];
	int reg_state, watchdog_timeo;
	unsigned int type, flags, hard_header_len, hw_features, features;
	const struct net_device_ops *netdev_ops;
	struct net_device_stats stats;
	struct net_device *next;
	long long priv[];
};
struct sipa_eth_init_data { char name[IFNAMSIZ]; u32 src_id; int netid; };
struct sipa_eth {
	int state;
	int gro_enable;
	struct net_device *netdev;
	int nic_id;
	struct net_device_stats *stats;
	struct sipa_eth_init_data *pdata;
};

/* debugfs: entries outlive the module unless something removes them. */
struct dentry;
struct seq_file { void *private; char text[1024]; size_t len; };
struct inode { void *i_private; };
struct file { int (*show)(struct seq_file *, void *); void *data; };
struct file_operations {
	struct module *owner;
	int (*open)(struct inode *, struct file *);
	ssize_t (*read)(struct file *, char *, size_t, long long *);
	long long (*llseek)(struct file *, long long, int);
	int (*release)(struct inode *, struct file *);
};
#define MAX_DENTRIES 64
struct dentry {
	char name[2 * IFNAMSIZ];
	struct dentry *parent; /* NULL: the debugfs top level */
	void *data;
	const struct file_operations *fops;
};
static struct dentry *dentries[MAX_DENTRIES];

static int fault_devm, fault_alloc_netdev, fault_register, fault_sysfs, fault_driver_register;
static int live_devres, live_netdevs;
static struct net_device *netdevs;
static int queue_lock;
static const struct net_device_ops sipa_eth_ops;

static void *devm_kzalloc(struct device *dev, size_t size, int gfp)
{
	struct devres *res;

	(void)gfp;
	if (fault_devm)
		return NULL;
	res = calloc(1, sizeof(*res));
	res->data = calloc(1, size);
	res->next = dev->devres;
	dev->devres = res;
	live_devres++;
	return res->data;
}

static void devres_release_all(struct device *dev)
{
	while (dev->devres) {
		struct devres *res = dev->devres;

		dev->devres = res->next;
		free(res->data);
		free(res);
		live_devres--;
	}
}

static int of_alias_get_id(struct device_node *np, const char *stem)
{
	assert(np && !strcmp(stem, "eth"));
	return np->alias;
}

static int of_property_read_s32(struct device_node *np, const char *name, s32 *value)
{
	if (strcmp(name, "sprd,netid"))
		return -EINVAL;
	*value = np->netid;
	return 0;
}

static int of_property_read_u32(struct device_node *np, const char *name, u32 *value)
{
	if (strcmp(name, "sprd,term-type"))
		return -EINVAL;
	*value = np->term;
	return 0;
}

static struct net_device *alloc_netdev(size_t priv, const char *name, int assign,
				      void (*setup)(struct net_device *))
{
	struct net_device *dev;

	(void)assign;
	if (fault_alloc_netdev)
		return NULL;
	dev = calloc(1, sizeof(*dev) + priv);
	fixture_strlcpy(dev->name, name, IFNAMSIZ);
	setup(dev);
	dev->next = netdevs;
	netdevs = dev;
	live_netdevs++;
	return dev;
}

static void *netdev_priv(const struct net_device *dev) { return (void *)dev->priv; }
static void ether_setup(struct net_device *dev) { dev->flags = IFF_BROADCAST | IFF_MULTICAST; }
static void eth_hw_addr_random(struct net_device *dev) { (void)dev; }
static void netif_carrier_off(struct net_device *dev) { (void)dev; }
static bool netif_queue_stopped(const struct net_device *dev) { (void)dev; return false; }

static int register_netdev(struct net_device *dev)
{
	require(dev->reg_state == NETREG_UNINITIALIZED, "register once");
	if (fault_register)
		return -ENOMEM;
	for (struct net_device *other = netdevs; other; other = other->next)
		if (other != dev && other->reg_state == NETREG_REGISTERED && !strcmp(other->name, dev->name))
			return -EEXIST;
	dev->reg_state = NETREG_REGISTERED;
	return 0;
}

static void unregister_netdev(struct net_device *dev)
{
	require(dev->reg_state == NETREG_REGISTERED, "unregister a registered netdev");
	dev->reg_state = NETREG_UNREGISTERED;
}

static void free_netdev(struct net_device *dev)
{
	struct net_device **link = &netdevs;

	/* free_netdev() BUG()s on a device that is still registered. */
	require(dev->reg_state != NETREG_REGISTERED, "unregister before free_netdev");
	while (*link != dev)
		link = &(*link)->next;
	*link = dev->next;
	free(dev);
	live_netdevs--;
}

static struct attribute **sysfs_file(struct kobject *kobj, const char *name)
{
	for (int i = 0; i < MAX_FILES; i++)
		if (kobj->files[i] && !strcmp(kobj->files[i]->name, name))
			return &kobj->files[i];
	return NULL;
}

static int sysfs_create_group(struct kobject *kobj, const struct attribute_group *group)
{
	if (fault_sysfs)
		return -ENOMEM;
	for (struct attribute **attr = group->attrs; *attr; attr++)
		if (sysfs_file(kobj, (*attr)->name))
			return -EEXIST;
	for (struct attribute **attr = group->attrs; *attr; attr++) {
		int i = 0;

		while (kobj->files[i])
			i++;
		kobj->files[i] = *attr;
	}
	return 0;
}

static void sysfs_remove_group(struct kobject *kobj, const struct attribute_group *group)
{
	/* An unnamed group: absent files are skipped. */
	for (struct attribute **attr = group->attrs; *attr; attr++) {
		struct attribute **file = sysfs_file(kobj, (*attr)->name);

		if (file)
			*file = NULL;
	}
}

static int sysfs_files(struct device *dev)
{
	int count = 0;

	for (int i = 0; i < MAX_FILES; i++)
		count += !!dev->kobj.files[i];
	return count;
}

static struct dentry *debugfs_find(const char *name, struct dentry *parent)
{
	/* A lookup walks the parent directory: a removed parent is freed memory. */
	if (parent)
		(void)*(volatile char *)parent->name;
	for (int i = 0; i < MAX_DENTRIES; i++)
		if (dentries[i] && dentries[i]->parent == parent && !strcmp(dentries[i]->name, name))
			return dentries[i];
	return NULL;
}

static struct dentry *debugfs_add(const char *name, struct dentry *parent, void *data,
				  const struct file_operations *fops)
{
	struct dentry *dentry;
	int i = 0;

	if (IS_ERR(parent))
		return parent;
	if (debugfs_find(name, parent))
		return ERR_PTR(-EEXIST);
	while (dentries[i])
		i++;
	assert(i < MAX_DENTRIES);
	dentry = calloc(1, sizeof(*dentry));
	fixture_strlcpy(dentry->name, name, sizeof(dentry->name));
	dentry->parent = parent;
	dentry->data = data;
	dentry->fops = fops;
	return dentries[i] = dentry;
}

static struct dentry *debugfs_create_dir(const char *name, struct dentry *parent)
{
	return debugfs_add(name, parent, NULL, NULL);
}

static struct dentry *debugfs_create_file(const char *name, int mode, struct dentry *parent,
					  void *data, const struct file_operations *fops)
{
	(void)mode;
	/* The debugfs proxy takes fops->owner while the file is open. */
	require(fops->owner == THIS_MODULE, "debugfs fops owner");
	return debugfs_add(name, parent, data, fops);
}

static void debugfs_remove(struct dentry *dentry)
{
	int slot = -1;

	if (IS_ERR_OR_NULL(dentry))
		return;
	for (int i = 0; i < MAX_DENTRIES; i++) {
		if (dentries[i] == dentry)
			slot = i;
		else if (dentries[i] && dentries[i]->parent == dentry)
			debugfs_remove(dentries[i]);
	}
	require(slot >= 0, "remove a live dentry");
	dentries[slot] = NULL;
	free(dentry);
}

/* As in Linux 6.18 and 7.3: debugfs_remove() is recursive. */
#define debugfs_remove_recursive debugfs_remove

static void debugfs_lookup_and_remove(const char *name, struct dentry *parent)
{
	if (IS_ERR(parent))
		return;
	debugfs_remove(debugfs_find(name, parent));
}

static int debugfs_count(void)
{
	int count = 0;

	for (int i = 0; i < MAX_DENTRIES; i++)
		count += !!dentries[i];
	return count;
}

static int single_open(struct file *file, int (*show)(struct seq_file *, void *), void *data)
{
	file->show = show;
	file->data = data;
	return 0;
}

static int single_release(struct inode *inode, struct file *file)
{
	(void)inode;
	(void)file;
	return 0;
}

static ssize_t seq_read(struct file *file, char *buf, size_t size, long long *pos)
{
	(void)file; (void)buf; (void)size; (void)pos;
	return 0;
}

static long long seq_lseek(struct file *file, long long offset, int whence)
{
	(void)file; (void)whence;
	return offset;
}

static void seq_puts(struct seq_file *m, const char *text)
{
	size_t len = strlen(text);

	assert(m->len + len < sizeof(m->text));
	memcpy(m->text + m->len, text, len + 1);
	m->len += len;
}

static void __attribute__((format(printf, 2, 3))) seq_printf(struct seq_file *m, const char *format, ...)
{
	va_list args;

	va_start(args, format);
	m->len += vsnprintf(m->text + m->len, sizeof(m->text) - m->len, format, args);
	va_end(args);
	assert(m->len < sizeof(m->text));
}

#define NDEV 2
static struct device_node nodes[NDEV] = { { 0, 1, 6 }, { 1, 2, 6 } };
static struct platform_device pdevs[NDEV];
static struct platform_driver *driver;
static int probe_result[NDEV];

static void platform_set_drvdata(struct platform_device *pdev, void *data) { pdev->dev.driver_data = data; }
static void *platform_get_drvdata(const struct platform_device *pdev) { return pdev->dev.driver_data; }
static void *dev_get_drvdata(const struct device *dev) { return dev->driver_data; }

/* really_probe() and device_unbind_cleanup(). */
static void bind(int i)
{
	struct device *dev = &pdevs[i].dev;

	require(driver && !dev->bound, "bind an unbound device");
	probe_result[i] = driver->probe(&pdevs[i]);
	if (probe_result[i]) {
		devres_release_all(dev);
		dev->driver_data = NULL;
	} else {
		dev->bound = true;
	}
}

/* __device_release_driver(): unbind through sysfs, or the driver going away. */
static void unbind(int i)
{
	struct device *dev = &pdevs[i].dev;

	if (!dev->bound)
		return;
	driver->remove(&pdevs[i]);
	devres_release_all(dev);
	dev->driver_data = NULL;
	dev->bound = false;
}

static int platform_driver_register(struct platform_driver *drv)
{
	if (fault_driver_register)
		return -ENOMEM;
	driver = drv;
	for (int i = 0; i < NDEV; i++)
		bind(i);
	return 0;
}

static void platform_driver_unregister(struct platform_driver *drv)
{
	require(driver == drv, "unregister the registered driver");
	for (int i = 0; i < NDEV; i++)
		unbind(i);
	driver = NULL;
}

/* PRODUCTION_FUNCTIONS */

static void settle(void)
{
	fault_devm = fault_alloc_netdev = fault_register = fault_sysfs = fault_driver_register = 0;
}

/* Open and read every "stats" file that debugfs still offers. A file of an
 * earlier binding reads freed memory. */
static void read_all_stats(void)
{
	for (int i = 0; i < MAX_DENTRIES; i++) {
		struct dentry *dentry = dentries[i];
		struct inode inode;
		struct file file = { 0 };
		struct seq_file m = { 0 };

		if (!dentry || strcmp(dentry->name, "stats"))
			continue;
		inode.i_private = dentry->data;
		assert(!dentry->fops->open(&inode, &file));
		m.private = file.data;
		assert(!file.show(&m, NULL));
		dentry->fops->release(&inode, &file);
	}
}

static struct dentry *stats_of(const char *name)
{
	struct dentry *top = debugfs_find(SIPA_ETH_IFACE_PREF, NULL);
	struct dentry *dir = top ? debugfs_find(name, top) : NULL;

	return dir ? debugfs_find("stats", dir) : NULL;
}

static void check_bound(int i)
{
	struct device *dev = &pdevs[i].dev;
	struct sipa_eth *eth = platform_get_drvdata(&pdevs[i]);
	struct device_attribute *gro;
	struct dentry *stats;
	char name[IFNAMSIZ], expect[96], value[PAGE_SIZE];
	struct inode inode;
	struct file file = { 0 };
	struct seq_file m = { 0 };

	require(dev->bound && !probe_result[i] && eth, "probe succeeds");
	snprintf(name, sizeof(name), "sipa_eth%d", nodes[i].alias);
	require(eth->pdata == dev->platform_data, "pdata of this probe");
	require(!strcmp(eth->pdata->name, name) && eth->pdata->netid == nodes[i].netid - 1 &&
		eth->pdata->src_id == (u32)nodes[i].term, "pdata parsed from the DT");
	require(!strcmp(eth->netdev->name, name) && eth->netdev->reg_state == NETREG_REGISTERED,
		"netdev registered under its DT name");
	require(sysfs_file(&dev->kobj, "gro_enable"), "attributes present");
	gro = (struct device_attribute *)*sysfs_file(&dev->kobj, "gro_enable");
	require(gro->show(dev, gro, value) > 0, "attribute reads this binding");
	stats = stats_of(name);
	require(stats && stats->data == eth, "debugfs stats of this binding");
	inode.i_private = stats->data;
	assert(!stats->fops->open(&inode, &file));
	m.private = file.data;
	assert(!file.show(&m, NULL));
	snprintf(expect, sizeof(expect), "DEVICE: %s, src_id %d, netid %d, state DOWN",
		 name, nodes[i].term, nodes[i].netid - 1);
	require(strstr(m.text, expect), "debugfs stats of this binding");
}

static void check_unbound(int i)
{
	struct device *dev = &pdevs[i].dev;
	char name[IFNAMSIZ];
	struct dentry *top = debugfs_find(SIPA_ETH_IFACE_PREF, NULL);

	snprintf(name, sizeof(name), "sipa_eth%d", nodes[i].alias);
	require(!dev->bound && !dev->driver_data && !dev->devres, "device released");
	require(!sysfs_files(dev), "sysfs attributes removed");
	for (int j = 0; top && j < MAX_DENTRIES; j++)
		require(!dentries[j] || dentries[j]->parent != top || strcmp(dentries[j]->name, name),
			"per-device debugfs directory removed");
	for (struct net_device *netdev = netdevs; netdev; netdev = netdev->next)
		require(strcmp(netdev->name, name), "netdev unregistered and freed");
}

static void check_unloaded(void)
{
	require(!driver, "driver unregistered");
	for (int i = 0; i < NDEV; i++)
		check_unbound(i);
	require(!debugfs_count(), "debugfs empty after rmmod");
	require(!live_netdevs && !live_devres, "nothing left allocated");
}

static void insmod(void)
{
	require(!sipa_eth_init(), "insmod");
	for (int i = 0; i < NDEV; i++)
		check_bound(i);
	read_all_stats();
}

static void rmmod(void)
{
	sipa_eth_exit();
	check_unloaded();
}

static ssize_t stale_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	(void)dev; (void)attr; (void)buf;
	abort();
}

static int stale_seq_show(struct seq_file *m, void *v)
{
	(void)v;
	return ((struct sipa_eth *)m->private)->state;
}

static int stale_open(struct inode *inode, struct file *file)
{
	return single_open(file, stale_seq_show, inode->i_private);
}

/* What an rmmod of a build without these rules leaves behind. */
static void older_build_unloaded(void)
{
	static struct device_attribute stale_gro = { .attr = { .name = "gro_enable" }, .show = stale_show };
	static const struct file_operations stale_fops = { .open = stale_open, .release = single_release };
	struct dentry *top = debugfs_add(SIPA_ETH_IFACE_PREF, NULL, NULL, NULL);

	for (int i = 0; i < NDEV; i++) {
		struct sipa_eth *freed = calloc(1, sizeof(*freed));
		char name[IFNAMSIZ];

		snprintf(name, sizeof(name), "sipa_eth%d", nodes[i].alias);
		debugfs_add("stats", debugfs_add(name, top, NULL, NULL), freed, &stale_fops);
		free(freed);
		pdevs[i].dev.platform_data = calloc(1, sizeof(struct sipa_eth_init_data));
		free(pdevs[i].dev.platform_data);
		pdevs[i].dev.kobj.files[0] = &stale_gro.attr;
	}
}

int main(int argc, char **argv)
{
	int scenario = argc > 1 ? atoi(argv[1]) : -1;

	for (int i = 0; i < NDEV; i++)
		pdevs[i].dev.of_node = &nodes[i];
	switch (scenario) {
	case 0: /* insmod and rmmod, repeatedly */
		for (int round = 0; round < 3; round++) {
			insmod();
			rmmod();
		}
		break;
	case 1: /* unbind and bind while the module stays loaded */
		insmod();
		for (int round = 0; round < 3; round++) {
			unbind(0);
			check_unbound(0);
			read_all_stats();
			bind(0);
			check_bound(0);
			check_bound(1);
		}
		rmmod();
		break;
	case 2: /* the interface was renamed while bound */
		insmod();
		fixture_strlcpy(((struct sipa_eth *)platform_get_drvdata(&pdevs[0]))->netdev->name, "wwan0", IFNAMSIZ);
		unbind(0);
		check_unbound(0);
		read_all_stats();
		bind(0);
		check_bound(0);
		rmmod();
		break;
	case 3: /* the attribute group cannot be created */
		fault_sysfs = 1;
		require(!sipa_eth_init(), "insmod");
		for (int i = 0; i < NDEV; i++) {
			require(probe_result[i] == -ENOMEM, "probe reports the sysfs error");
			check_unbound(i);
		}
		require(!live_netdevs && !live_devres, "nothing left allocated");
		read_all_stats();
		settle();
		for (int i = 0; i < NDEV; i++) {
			bind(i);
			check_bound(i);
		}
		rmmod();
		break;
	case 4: /* each earlier probe failure, then a probe that succeeds */
		for (int fault = 0; fault < 3; fault++) {
			fault_devm = fault == 0;
			fault_alloc_netdev = fault == 1;
			fault_register = fault == 2;
			require(!sipa_eth_init(), "insmod");
			for (int i = 0; i < NDEV; i++) {
				require(probe_result[i] < 0, "probe reports the error");
				check_unbound(i);
			}
			require(!live_netdevs && !live_devres, "nothing left allocated");
			settle();
			for (int i = 0; i < NDEV; i++) {
				bind(i);
				check_bound(i);
			}
			rmmod();
		}
		break;
	case 5: /* insmod after the rmmod of an older build */
		older_build_unloaded();
		insmod();
		rmmod();
		insmod();
		rmmod();
		break;
	case 6: /* platform_driver_register() fails */
		fault_driver_register = 1;
		require(sipa_eth_init() == -ENOMEM, "insmod reports the error");
		check_unloaded();
		settle();
		insmod();
		rmmod();
		break;
	default:
		fprintf(stderr, "unknown scenario %d\n", scenario);
		return 2;
	}
	return 0;
}
