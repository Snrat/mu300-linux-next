'use strict';
'require mu300.battery-view as BatteryView';

// UMS9620 models: the ucode daemon unisoc-battery-history keeps the samples.
return BatteryView.view('unisoc-battery-history');
