"""The U30 Air's UFS host driver against the two forms of the UFS core's power mode callback.

"scsi: ufs: core: Introduce a new ufshcd vops negotiate_pwr_mode()" took one parameter from pwr_change_notify and moved
copying the desired mode into the core. It is in 7.1 and later and was backported to 6.18.68, but not to 7.0.y, 6.12.y
or older, so no single version number separates the two forms.

The whole driver is compiled with the host's C compiler against stand-ins for the kernel calls it makes, once per
kernel, and then run: every kernel has to get the same M-PHY write, the same final mode and the same order. The second
half is the vdd-mphy supply: the core calls ->exit() only after a successful ->init(), so a failing init has to
switch the supply off itself.
"""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

TOP = Path(__file__).resolve().parents[1]
HOST = TOP / 'upstream/port/drivers/ufs/host'
CC = shutil.which('gcc') or shutil.which('cc')

# kernel: the callback still takes the desired mode; POST_CHANGE also comes, with NULL, after a failed change
KERNELS = {(6, 18, 67): (True, False), (6, 18, 68): (False, False), (7, 0, 14): (True, False),
           (7, 1, 0): (False, False), (7, 3, 9): (False, True)}

HEADERS = ('linux/unaligned.h', 'linux/clk.h', 'linux/regulator/consumer.h', 'linux/delay.h', 'linux/mfd/syscon.h',
           'linux/of.h', 'linux/platform_device.h', 'linux/regmap.h', 'linux/time.h', 'linux/version.h',
           'linux/nvmem-consumer.h', 'linux/reset.h', 'ufs/ufshcd.h', 'ufs/ufs.h', 'ufshcd-pltfrm.h', 'ufs/ufshci.h',
           'ufs/ufs_quirks.h', 'ufs/unipro.h')

KERNEL = r'''
#pragma once
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint32_t u32;
#define __iomem
#define __maybe_unused __attribute__((unused))
#define unlikely(x) (x)
#define GFP_KERNEL 0
#define ENODEV 19
#define ENOMEM 12
#define EINVAL 22
#define EAGAIN 11
#define ENOTSUPP 524
#define EIO 5
#define IS_ERR(p) ((uintptr_t)(p) >= (uintptr_t)-4095)
#define IS_ERR_OR_NULL(p) (!(p) || IS_ERR(p))
#define PTR_ERR(p) ((long)(intptr_t)(p))
#define ERR_PTR(e) ((void *)(intptr_t)(e))
#define KERNEL_VERSION(a, b, c) (((a) << 16) + ((b) << 8) + (c))
static inline __attribute__((format(printf, 1, 2))) void ignored(const char *text, ...) { (void)text; }
#define dev_info(dev, ...) ((void)(dev), ignored(__VA_ARGS__))
#define dev_warn dev_info
#define dev_err dev_info
#define pr_err ignored

struct device_node { int unused; };
struct device { struct device_node *of_node; void *drvdata; };
struct platform_device { struct device dev; };
#define to_platform_device(d) ((struct platform_device *)(d))
static inline void *dev_get_drvdata(struct device *dev) { return dev->drvdata; }
static inline void *devm_kzalloc(struct device *dev, size_t n, int gfp) { (void)dev; (void)gfp; return calloc(1, n); }
static inline void devm_kfree(struct device *dev, void *p) { (void)dev; free(p); }
static inline void kfree(void *p) { free(p); }

/* which lookup of one init fails (counted from 1, 0 = none), and what is switched on */
static int lookup, fail_at, mphy_on;
static inline bool this_one_fails(void) { return ++lookup == fail_at; }

static u32 mmio[0x400];
static inline void *devm_ioremap(struct device *dev, unsigned long at, size_t n) { (void)dev; (void)at; (void)n; return mmio; }
static inline u32 readl(const void *p) { (void)p; return 0; }
static inline void writel(u32 v, void *p) { (void)v; (void)p; }
static inline void usleep_range(int a, int b) { (void)a; (void)b; }
static inline void udelay(int a) { (void)a; }
static inline void mdelay(int a) { (void)a; }

struct nvmem_cell { int unused; };
static struct nvmem_cell cell;
static inline struct nvmem_cell *nvmem_cell_get(struct device *dev, const char *n) { (void)dev; (void)n; return &cell; }
static inline void *nvmem_cell_read(struct nvmem_cell *c, size_t *len) { (void)c; *len = 4; return calloc(1, 4); }
static inline void nvmem_cell_put(struct nvmem_cell *c) { (void)c; }
static inline u32 get_unaligned_le32(const void *p) { u32 v; memcpy(&v, p, 4); return v; }

struct regulator { int unused; };
static struct regulator mphy;
static inline struct regulator *devm_regulator_get(struct device *dev, const char *n) { (void)dev; (void)n; return &mphy; }
static inline int regulator_enable(struct regulator *r) { (void)r; mphy_on++; return 0; }
static inline int regulator_disable(struct regulator *r) { (void)r; mphy_on--; return 0; }

struct clk { int unused; };
static struct clk clock;
static inline struct clk *devm_clk_get(struct device *dev, const char *n) { (void)dev; (void)n; return &clock; }
static inline int clk_set_parent(struct clk *c, struct clk *p) { (void)c; (void)p; return 0; }

struct regmap { int unused; };
static struct regmap map;
static inline struct regmap *syscon_regmap_lookup_by_phandle_args(struct device_node *np, const char *n, int count,
								  unsigned int *args)
{
	(void)np; (void)n;
	if (this_one_fails())
		return ERR_PTR(-ENODEV);
	for (int i = 0; i < count; i++)
		args[i] = 1;
	return &map;
}
static inline int regmap_update_bits(struct regmap *m, u32 r, u32 k, u32 v) { (void)m; (void)r; (void)k; (void)v; return 0; }
static inline int regmap_read(struct regmap *m, u32 r, u32 *v) { (void)m; (void)r; *v = 1; return 0; }

struct reset_control { int unused; };
static struct reset_control reset;
static inline struct reset_control *devm_reset_control_get(struct device *dev, const char *n)
{
	(void)dev; (void)n;
	return this_one_fails() ? ERR_PTR(-ENODEV) : &reset;
}
static inline int reset_control_assert(struct reset_control *r) { (void)r; return 0; }
static inline int reset_control_deassert(struct reset_control *r) { (void)r; return 0; }

typedef struct { int unused; } spinlock_t;
struct Scsi_Host { spinlock_t *host_lock; };
#define spin_lock_irqsave(l, f) ((void)(l), (f) = 0)
#define spin_unlock_irqrestore(l, f) ((void)(l), (void)(f))

enum ufs_notify_change_status { PRE_CHANGE, POST_CHANGE };
enum ufs_pm_op { UFS_RUNTIME_PM };
enum uic_cmd_dme { UIC_CMD_DME_HIBER_ENTER = 0x17, UIC_CMD_DME_HIBER_EXIT = 0x18 };
enum { UFS_HS_G3 = 3, UFS_HS_G4 = 4 };
struct ufs_pa_layer_attr { u32 gear_rx, gear_tx, lane_rx, lane_tx, pwr_rx, pwr_tx, hs_rate; };
struct ufs_hba_variant_ops;
struct ufs_hba {
	struct device *dev;
	struct Scsi_Host *host;
	const struct ufs_hba_variant_ops *vops;
	void *priv;
	u32 quirks, caps, capabilities, ahit;
	struct { unsigned long delay_ms; } clk_gating;
};
struct ufs_hba_variant_ops {
	const char *name;
	int (*init)(struct ufs_hba *);
	void (*exit)(struct ufs_hba *);
	u32 (*get_ufs_hci_version)(struct ufs_hba *);
	int (*hce_enable_notify)(struct ufs_hba *, enum ufs_notify_change_status);
#ifdef TAKES_DESIRED_MODE
	int (*pwr_change_notify)(struct ufs_hba *, enum ufs_notify_change_status status,
				 const struct ufs_pa_layer_attr *desired_pwr_mode,
				 struct ufs_pa_layer_attr *final_params);
#else
	int (*negotiate_pwr_mode)(struct ufs_hba *, const struct ufs_pa_layer_attr *desired_pwr_mode,
				  struct ufs_pa_layer_attr *final_params);
	int (*pwr_change_notify)(struct ufs_hba *, enum ufs_notify_change_status status,
				 struct ufs_pa_layer_attr *final_params);
#endif
	void (*hibern8_notify)(struct ufs_hba *, enum uic_cmd_dme, enum ufs_notify_change_status);
	void (*dbg_register_dump)(struct ufs_hba *);
	int (*device_reset)(struct ufs_hba *);
	int (*suspend)(struct ufs_hba *, enum ufs_pm_op, enum ufs_notify_change_status);
	int (*resume)(struct ufs_hba *, enum ufs_pm_op);
};
#define UFSHCD_QUIRK_BROKEN_UFS_HCI_VERSION 1
#define UFSHCD_QUIRK_DELAY_BEFORE_DME_CMDS 2
#define UFSHCD_CAP_CLK_GATING 1
#define UFSHCD_CAP_HIBERN8_WITH_CLK_GATING 2
#define UFSHCD_CAP_WB_EN 4
#define MASK_AUTO_HIBERN8_SUPPORT 0x800000
#define REG_INTERRUPT_ENABLE 0x24
#define UIC_COMMAND_COMPL 0x400
#define PA_TXHSADAPTTYPE 0x15D4
#define VS_MPHYCFGUPDT 0xD085
#define UIC_ARG_MIB_SEL(a, s) ((((a) & 0xFFFF) << 16) | ((s) & 0xFFFF))
#define UIC_ARG_MIB(a) UIC_ARG_MIB_SEL(a, 0)
#define UIC_ARG_MPHY_RX_GEN_SEL_INDEX(l) (4 + (l))
static inline void ufshcd_set_variant(struct ufs_hba *hba, void *v) { hba->priv = v; }
static inline void *ufshcd_get_variant(struct ufs_hba *hba) { return hba->priv; }
static inline int ufshcd_dme_set(struct ufs_hba *hba, u32 attr, u32 v)
{
	(void)hba;
	printf("dme %04x=%u\n", attr >> 16, v);
	return 0;
}
static inline u32 ufshcd_readl(struct ufs_hba *hba, u32 reg) { (void)hba; (void)reg; return 0; }
static inline void ufshcd_writel(struct ufs_hba *hba, u32 v, u32 reg) { (void)hba; (void)v; (void)reg; }
static inline bool ufshcd_is_auto_hibern8_supported(struct ufs_hba *hba)
{
	return hba->capabilities & MASK_AUTO_HIBERN8_SUPPORT;
}

struct dev_pm_ops { int (*suspend)(struct device *); int (*prepare)(struct device *); void (*complete)(struct device *); };
#define SET_SYSTEM_SLEEP_PM_OPS(s, r) .suspend = s,
#define SET_RUNTIME_PM_OPS(s, r, i)
static inline int ufshcd_system_suspend(struct device *dev) { (void)dev; return 0; }
static inline int ufshcd_system_resume(struct device *dev) { (void)dev; return 0; }
static inline int ufshcd_suspend_prepare(struct device *dev) { (void)dev; return 0; }
static inline void ufshcd_resume_complete(struct device *dev) { (void)dev; }
struct of_device_id { const char *compatible; };
#define of_match_ptr(p) (p)
struct platform_driver {
	int (*probe)(struct platform_device *);
	void (*remove)(struct platform_device *);
	struct { const char *name; const struct dev_pm_ops *pm; const struct of_device_id *of_match_table; } driver;
};
static const struct ufs_hba_variant_ops *registered;
static inline int ufshcd_pltfrm_init(struct platform_device *p, const struct ufs_hba_variant_ops *v)
{
	(void)p;
	registered = v;
	return 0;
}
static inline void ufshcd_pltfrm_remove(struct platform_device *p) { (void)p; }
#define module_platform_driver(d) static struct platform_driver *the_driver = &d;
#define MODULE_DESCRIPTION(s)
#define MODULE_LICENSE(s)
'''

MAIN = r'''
#include "ufs-sprd-qogirn6pro.c"

static int change(const struct ufs_pa_layer_attr *m, int error)
{
	printf("change rx=%u/%u/%u tx=%u/%u/%u rate=%u\n", m->gear_rx, m->lane_rx, m->pwr_rx, m->gear_tx, m->lane_tx,
	       m->pwr_tx, m->hs_rate);
	return error;
}

/* ufshcd_config_pwr_mode() and ufshcd_change_power_mode() of the kernel under test */
static int config_pwr_mode(struct ufs_hba *hba, struct ufs_pa_layer_attr *desired, int error)
{
	struct ufs_pa_layer_attr final_params = { 0 };
	int ret;

#ifdef TAKES_DESIRED_MODE
	ret = hba->vops->pwr_change_notify(hba, PRE_CHANGE, desired, &final_params);
	if (ret)
		memcpy(&final_params, desired, sizeof(final_params));
	ret = change(&final_params, error);
	if (!ret)
		printf("post %d\n", hba->vops->pwr_change_notify(hba, POST_CHANGE, NULL, &final_params));
#else
	ret = hba->vops->negotiate_pwr_mode ? hba->vops->negotiate_pwr_mode(hba, desired, &final_params) : -ENOTSUPP;
	if (ret)
		memcpy(&final_params, desired, sizeof(final_params));
	hba->vops->pwr_change_notify(hba, PRE_CHANGE, &final_params);
	ret = change(&final_params, error);
	if (!ret)
		printf("post %d\n", hba->vops->pwr_change_notify(hba, POST_CHANGE, &final_params));
#ifdef POST_AFTER_FAILURE
	else
		hba->vops->pwr_change_notify(hba, POST_CHANGE, NULL);
#endif
#endif
	return ret;
}

int main(int argc, char **argv)
{
	static spinlock_t lock;
	static struct device_node node;
	static struct Scsi_Host host = { &lock };
	static struct platform_device pdev;
	static struct ufs_hba hba = { .host = &host };
	struct ufs_pa_layer_attr mode = { 4, 4, 2, 2, 1, 1, 2 };

	pdev.dev.of_node = &node;
	hba.dev = &pdev.dev;
	the_driver->probe(&pdev);
	hba.vops = registered;
	if (argc > 1 && !strcmp(argv[1], "supply")) {
		int lookups, ret = hba.vops->init(&hba);

		lookups = lookup;
		printf("good init %d supply %d\n", ret, mphy_on);
		hba.vops->exit(&hba);
		printf("exit supply %d\n", mphy_on);
		for (fail_at = 1; fail_at <= lookups; fail_at++) {
			lookup = mphy_on = 0;
			ret = hba.vops->init(&hba);
			printf("lookup %d failed: init %s supply %d\n", fail_at, ret ? "failed" : "passed", mphy_on);
		}
		return 0;
	}
	config_pwr_mode(&hba, &mode, 0);
	mode.gear_rx = mode.gear_tx = UFS_HS_G3;
	config_pwr_mode(&hba, &mode, 0);
	config_pwr_mode(&hba, &mode, -EIO);
	return 0;
}
'''


@unittest.skipUnless(CC, 'needs a C compiler')
class UfsHostDriver(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.dir = Path(scratch.name)
        (self.dir / 'kernel.h').write_text(KERNEL)
        (self.dir / 'main.c').write_text(MAIN)
        for name in HEADERS:
            header = self.dir / 'include' / name
            header.parent.mkdir(parents=True, exist_ok=True)
            header.write_text('#include "kernel.h"\n')

    def build(self, kernel):
        desired, post_after_failure = KERNELS[kernel]
        binary = self.dir / ('driver-' + '.'.join(map(str, kernel)))
        # the kernel makes the pointer mismatch an error (scripts/Makefile.extrawarn); older host compilers only warn
        built = subprocess.run(
            [CC, '-std=gnu11', '-Wall', '-Werror', '-Werror=incompatible-pointer-types', '-Wno-unused-function',
             '-Wno-unused-variable', '-DCONFIG_PM_SLEEP', f'-I{self.dir}', f'-I{self.dir / "include"}', f'-I{HOST}',
             '-DLINUX_VERSION_CODE=%d' % ((kernel[0] << 16) + (kernel[1] << 8) + kernel[2]),
             *(['-DTAKES_DESIRED_MODE'] if desired else []), *(['-DPOST_AFTER_FAILURE'] if post_after_failure else []),
             str(self.dir / 'main.c'), '-o', str(binary)], capture_output=True, text=True)
        self.assertEqual(built.returncode, 0, 'the driver does not build for Linux %d.%d.%d:\n' % kernel
                         + built.stderr[:1500])
        return binary

    def run_driver(self, kernel, *args):
        r = subprocess.run([str(self.build(kernel)), *args], capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout.splitlines()

    def test_every_kernel_gets_the_same_power_mode_change(self):
        for kernel in KERNELS:
            with self.subTest(kernel='%d.%d.%d' % kernel):
                self.assertEqual(self.run_driver(kernel), [
                    'dme 15d4=0', 'change rx=4/2/1 tx=4/2/1 rate=2', 'post 0',    # HS-G4: adapt type first
                    'change rx=3/2/1 tx=3/2/1 rate=2', 'post 0',                  # below HS-G4: no adapt
                    'change rx=3/2/1 tx=3/2/1 rate=2'])                           # a failed change

    def test_a_failed_init_leaves_the_mphy_supply_off(self):
        lines = self.run_driver((6, 18, 67), 'supply')
        self.assertEqual(lines[:2], ['good init 0 supply 1', 'exit supply 0'])
        self.assertEqual(lines[2:], [f'lookup {n} failed: init failed supply 0' for n in range(1, 9)])


if __name__ == '__main__':
    unittest.main()
