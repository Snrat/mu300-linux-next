"""The Pro models' Wi-Fi driver (AIC8800) with a firmware that answers late or not at all, and what it tells about each
client, run on the host with fixtures/aic_commands.c and aic_bsp.c."""
import os
import re
import tempfile
import unittest

import aic_source as aic


@unittest.skipUnless(os.name == 'posix', 'C fixture')
class Commands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix='aic-commands-')
        cls.addClassCleanup(folder.cleanup)
        cmds, header, send, receive, main, defs = (aic.read('aic8800_fdrv/' + n) for n in ('rwnx_cmds.c', 'rwnx_cmds.h', 'rwnx_msg_tx.c', 'rwnx_msg_rx.c', 'rwnx_main.c', 'rwnx_defs.h'))
        types = '\n'.join([aic.between(header, '#define RWNX_CMD_FLAG_NONBLOCK', '#define RWNX_CMD_MAX_QUEUED'), '#define RWNX_80211_CMD_TIMEOUT_MS 6000',
                           'struct rwnx_hw; struct rwnx_cmd;\n' + aic.between(header, 'typedef int (*msg_cb_fct)', 'static inline void put_u16'),
                           aic.between(header, 'enum rwnx_cmd_mgr_state {', 'void rwnx_cmd_mgr_init('),
                           aic.between(aic.read('aic8800_fdrv/hal_desc.h'), 'union rwnx_rate_ctrl_info {', '\n};') + '\n};',
                           aic.struct(aic.read('aic8800_fdrv/lmac_mac.h'), 'mac_chan_def'), *(aic.struct(aic.read('aic8800_fdrv/lmac_msg.h'), n) for n in ('scanu_start_req', 'scanu_vendor_ie_req'))])
        array = '\n'.join(re.findall(r'(?m)^#define RWNX_CMD_(?:ARRAY|HIGH_WATER)_SIZE.*$', send + header + defs + aic.read('aic8800_fdrv/rwnx_msg_tx.h')))
        sending = '\n'.join([array, 'static struct rwnx_cmd cmd_array[RWNX_CMD_ARRAY_SIZE]; static int cmd_array_index; static spinlock_t cmd_array_lock; void rwnx_cmd_free(struct rwnx_cmd *cmd);',
                             *(aic.function(cmds, n) for n in ('cmd_complete', 'cmd_mgr_queue_force_defer')), aic.function(cmds, 'cmd_mgr_waited', True),
                             *(aic.function(cmds, n) for n in ('cmd_mgr_queue', 'cmd_mgr_task_process', 'cmd_mgr_run_callback', 'cmd_mgr_msgind', 'cmd_mgr_print', 'cmd_mgr_drain')),
                             *(aic.function(send, n) for n in ('rwnx_cmd_malloc', 'rwnx_cmd_free', 'rwnx_check_cmd_array_empty', 'rwnx_msg_zalloc', 'rwnx_msg_free', 'rwnx_send_msg', 'rwnx_send_msg1',
                                                               'rwnx_send_reset', 'rwnx_send_start', 'rwnx_send_add_if ', 'rwnx_send_remove_if ', 'get_chan_flags', 'chan_to_fw_pwr', 'rwnx_send_scanu_req'))])
        counters = 'rx_bytes' in aic.struct(defs, 'rwnx_sta_stats')
        names = ['rwnx_fw_alive', 'rwnx_scan_give_up', 'rwnx_wifi_power_off', 'rwnx_open', 'rwnx_close', 'rwnx_cfg80211_scan', 'rwnx_cfgp2p_stop_p2p_device', 'rwnx_set_mac_address', 'rwnx_cfg80211_change_iface', 'rwnx_station_counters', 'rwnx_cfg80211_add_station', 'rwnx_station_left', 'rwnx_cfg80211_del_station_compat',
                 'apm_staloss_work_process', 'rwnx_cfg80211_start_ap', 'rwnx_station_find', 'rwnx_station_read', 'rwnx_fill_station_info', 'rwnx_cfg80211_get_station', 'rwnx_cfg80211_dump_station']
        production = aic.function(defs, 'rwnx_sta_join', True) + aic.function(receive, 'rwnx_rx_scanu_start_cfm') + '\n'.join(aic.function(main, n, optional=n in ('rwnx_fw_alive', 'rwnx_scan_give_up', 'rwnx_wifi_power_off') or n.startswith('rwnx_station_'))
                                                                           for n in names if counters or 'staloss' not in n)
        production += aic.body(main, main.index('static int\nrwnx_cfg80211_remain_on_channel_(')) + '\n'
        if 'reord_find_sta' not in aic.read('aic8800_fdrv/rwnx_rx.c'):  # the old driver looked for the record itself
            production = re.sub(r'struct reord_ctrl_info \*[^;]*;', '', re.sub(r'list_for_each_entry_safe\(reord_info.*?break;\s*\}\s*\}', '', production, flags=re.S))
        code = (aic.FIXTURES / 'aic_commands.c').read_text()
        for mark, text in (('command types', types), ('rwnx_sta_stats', aic.struct(defs, 'rwnx_sta_stats')), ('sending', sending), ('main', production)):
            code = code.replace(f'/* PRODUCTION: {mark} */', text)
        cls.program = aic.build(folder.name, 'commands', code, '-Wno-address', '-Wno-implicit-fallthrough', *(['-DCOUNTERS'] if counters else []))
        cls.names = re.findall(r'ONE\((\w+)\)', code.split('} cases[] = {')[1])

    def test_every_case(self):
        self.assertEqual(len(self.names), 32)
        for name in self.names:
            with self.subTest(name):
                self.assertEqual(aic.run(self.program, name), '')

    def test_loading_the_firmware(self):
        driver, header, power = (aic.read('aic8800_bsp/' + n) for n in ('aic_bsp_driver.c', 'aic_bsp_driver.h', 'aicsdio.c'))
        types = '\n'.join([aic.between(header, '#define RWNX_CMD_FLAG_NONBLOCK', '#define RWNX_CMD_MAX_QUEUED'), aic.between(header, 'enum rwnx_cmd_mgr_state {', '\n};') + '\n};',
                           'enum { BUS_DOWN_ST, BUS_UP_ST, BUS_HOLD_ST };', aic.struct(header, 'rwnx_cmd'), 'struct aic_sdio_dev;',
                           re.search(r'typedef int \(\*msg_cb_fct\)[^;]*;', header).group(0), aic.struct(header, 'rwnx_cmd_mgr')])
        code = (aic.FIXTURES / 'aic_bsp.c').read_text()
        for mark, text in (('command types', types), ('sending', ''.join(aic.function(driver, n) for n in ('cmd_complete', 'cmd_mgr_queue', 'cmd_mgr_run_callback', 'cmd_mgr_msgind', 'rwnx_send_msg'))),
                           ('power', aic.function(power, 'aicbsp_set_subsys')), ('the rfkill of Bluetooth', aic.function(aic.read('aic_bt_rfkill.c'), 'aic_bt_block'))):
            code = code.replace(f'/* PRODUCTION: {mark} */', text)
        with tempfile.TemporaryDirectory(prefix='aic-bsp-') as folder:
            self.assertEqual(aic.run(aic.build(folder, 'bsp', code)), '')

    def test_what_is_sent_counts_once_and_for_a_client_only(self):
        tx = aic.read('aic8800_fdrv/rwnx_tx.c')
        code = """#include "aic_kernel.h"
#define NX_REMOTE_STA_MAX 32
#define TXU_CNTRL_MGMT 8
static bool is_multicast_sta(int i) { return i >= NX_REMOTE_STA_MAX; }
struct rwnx_sta { u8 sta_idx; bool valid; struct { u64 tx_packets, tx_bytes; } stats; };
struct rwnx_sw_txhdr { struct rwnx_sta *rwnx_sta; u16 frame_len; struct { struct { u16 flags; } host; } desc; };
""" + aic.function(tx, 'rwnx_sta_tx_account') + """
int main(void) {
    struct rwnx_sta s = { 3, true }, all = { 33, true }; struct rwnx_sw_txhdr t = { &s, 1400 };
    rwnx_sta_tx_account(&t); IS(s.stats.tx_bytes, 1400, "counted"); IS(s.stats.tx_packets, 1, "once");
    t.desc.host.flags = TXU_CNTRL_MGMT; rwnx_sta_tx_account(&t); t.desc.host.flags = 0; s.valid = false; rwnx_sta_tx_account(&t); IS(s.stats.tx_bytes, 1400, "not management, nor after it left");
    t.rwnx_sta = &all; rwnx_sta_tx_account(&t); IS(all.stats.tx_bytes, 0, "not what goes to everybody"); t.rwnx_sta = NULL; rwnx_sta_tx_account(&t); return 0; }"""
        with tempfile.TemporaryDirectory(prefix='aic-tx-') as folder:
            self.assertEqual(aic.run(aic.build(folder, 'tx', code)), '')
        push = aic.function(tx, 'rwnx_tx_push')  # beside the interface's own counters: never for a frame that is pushed again
        self.assertEqual(push.count('rwnx_sta_tx_account(sw_txhdr);'), 1)
        self.assertRegex(push, r'net_stats\.tx_bytes \+= sw_txhdr->frame_len;\s*rwnx_sta_tx_account\(sw_txhdr\);')


if __name__ == '__main__':
    unittest.main()
