"""Execute the native shell estimator with failed/healthy fake thermal zones."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

TOP = Path(__file__).resolve().parents[1]
DRIVER = TOP/'devices/u30pro/native/kernel/ums9632/overlay/drivers/unisoc_platform/thermal_sensor/u30pro_sprd_shell_thm.c'


class ShellThermalLogging(unittest.TestCase):
    @unittest.skipUnless(shutil.which('cc'), 'requires host C compiler')
    def test_each_failure_is_said_once_without_changing_fallback_or_hot_readings(self):
        source=DRIVER.read_text()
        constants='\n'.join(line for line in source.splitlines() if line.startswith(('#define SHELL_THM_', '#define COEFF(', '#define HTY(')))
        callbacks=source[source.index('static int shell_virt_temp('):source.index('static void shell_work(')]
        prelude=r'''
#include <errno.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
static int warnings, debug_messages, notes;
#define pr_warn_ratelimited(...) (++warnings)
#define pr_warn(...) (++warnings)
#define pr_info(...) (++notes)
#define dev_dbg_ratelimited(...) (++debug_messages)
#define div_s64(a,b) ((a)/(b))
#define WRITE_ONCE(a,b) ((a)=(b))
struct thermal_zone_device { int value, error; };
static int thermal_zone_get_temp(struct thermal_zone_device *tz,int *value) {
 if(tz->error)return tz->error;
 *value=tz->value;return 0;
}
struct shell_sensor {
 void *dev; int nsensor, ntemp, index; const char **sensor_names;
 struct thermal_zone_device **ntc, *board; int *coeff,*hty_temp,*ntc_temp_diff;
 int const_temp,virt_temp_diff,last_temp,cur_temp; bool init_flag,have_temp,*unread;
};
'''
        checks=r'''
int main(void) {
 struct thermal_zone_device wcn={40000,-EIO},board={43000,0};
 struct thermal_zone_device *sensors[]={&wcn}; const char *names[]={"wcn-thmzone"};
 int coeff[]={10000},history[]={25000}; bool unread[1]={false};
 struct shell_sensor s={.nsensor=1,.ntemp=1,.sensor_names=names,.ntc=sensors,
  .board=&board,.coeff=coeff,.hty_temp=history,.unread=unread,.last_temp=120000,.init_flag=true};
 for(int i=0;i<100;i++) { shell_update(&s); if(!s.have_temp||s.cur_temp!=43000)return 1; }
 if(warnings||debug_messages!=100)return 2;
 wcn.error=0;s.last_temp=120000;
 shell_update(&s);if(s.cur_temp!=40000||notes)return 3;
 // An open input reads a constant 124872 (the F50 Pro has two): one line, however long it lasts.
 wcn.value=124872;
 for(int i=0;i<1000;i++) { shell_update(&s); if(s.cur_temp!=43000)return 4; }
 if(warnings!=1||notes)return 5;
 wcn.value=41000;s.last_temp=120000;shell_update(&s);if(s.cur_temp!=41000||notes!=1)return 6;
 wcn.value=125000;shell_update(&s);if(s.cur_temp!=43000||warnings!=2)return 7;
 // A WCN read error stays quiet; it neither uses up the line for the open input nor is its end worth one.
 wcn.value=41000;s.last_temp=120000;shell_update(&s);if(notes!=2)return 8;
 wcn.error=-EIO;shell_update(&s);wcn.error=0;wcn.value=124872;shell_update(&s);if(warnings!=3)return 9;
 wcn.value=41000;shell_update(&s);wcn.error=-EIO;shell_update(&s);wcn.error=0;shell_update(&s);if(warnings!=3||notes!=3)return 10;
 names[0]="pa-thmzone";wcn.error=-EIO;
 shell_update(&s);if(s.cur_temp!=43000||warnings!=4)return 11;
 shell_update(&s);if(warnings!=4)return 12;
 // Without the board sensor, too, the last value stays and every failure of it is said.
 board.error=-EIO;s.cur_temp=57000;
 shell_update(&s);shell_update(&s);if(s.cur_temp!=57000||warnings!=6)return 13;
 return 0;
}
'''
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);path=root/'shell.c';binary=root/'shell'
            path.write_text(prelude+constants+'\n'+callbacks+checks)
            subprocess.run(['cc','-std=c99','-Wall','-Werror',str(path),'-o',str(binary)],check=True,capture_output=True)
            self.assertEqual(subprocess.run([str(binary)]).returncode,0)


if __name__ == '__main__': unittest.main()
