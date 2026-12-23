import { world as w } from 'world';
export const LOG_PID = 1, LOG_DAEMON = 2, LOG_INFO = 6, LOG_ERR = 3;
export function openlog() {};
export function syslog(level, text) { push(w.said, (level == LOG_ERR ? 'ERROR ' : '') + text); };
