'use strict';
'require mu300.battery-view as BatteryView';

// U30 Pro: the u30pro-battlog daemon (native-control overlay) publishes them.
return BatteryView.view('u30pro.battery');
