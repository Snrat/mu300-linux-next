// Stands in for netifd's interface list: ARGV[0] holds what the dump answers.
import * as fs from 'fs';
import * as uloop from 'uloop';
import { connect } from 'ubus';
uloop.init();
const bus=connect();
const list=bus.publish('network.interface',{dump:{call:()=>json(fs.readfile(ARGV[0]))}});
uloop.run();
