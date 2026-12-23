import * as fs from 'fs';
// the build of the test interpreter has no digest module
export function sha256(text) {
	let file = `${getenv('PORTAL_WORLD')}/digest`, f = fs.open(file, 'w');
	f.write(text); f.close();
	let p = fs.popen(`sha256sum < ${file}`), out = p.read(64);
	p.close();
	return out;
};
