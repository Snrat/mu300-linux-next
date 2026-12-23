// The words of the sign-in page. %s and %d are filled in by the page; everything is escaped there.
export const TEXTS = {
	en: {
		title: 'Sign in to use the internet', user: 'User name', password: 'Password', sign_in: 'Sign in', or: 'or', guest: 'Continue as a guest',
		guest_time: 'Guests: %s', remember: 'Keep me signed in on this browser', strict: 'You sign in again each time this device rejoins the Wi-Fi.',
		nobody: 'Signing in is not possible at the moment. Ask the person who runs this hotspot.',
		online: 'You are online', as_guest: 'Guest', left: 'Time left', data: 'Data left', used: 'Used', speed: 'Speed limit', no_limit: 'no limit', sign_out: 'Sign out',
		free: 'This device needs no sign-in', free_text: 'You can use the internet.',
		blocked: 'This device is blocked', blocked_text: 'Ask the person who runs this hotspot.',
		manage: 'Manage this device', manage_text: 'Enter the administrator password of this device (user root). Its settings pages then open for 30 minutes, for this phone or computer only.',
		root_password: 'Administrator password', open: 'Unlock', back: 'Back', managing: 'The settings pages are open for %s', go: 'Open the settings pages', stop: 'Lock them again',
		d: '%d d', h: '%d h', m: '%d min', s: '%d s',
		ended: { time: 'Your time is used up.', data: 'Your data allowance is used up.', admin: 'The administrator ended your session.', account: 'Your account was changed. Sign in again.', expired: 'Your account has expired.',
			reconnect: 'This device has joined the Wi-Fi again. Sign in again.', link: 'The cable was unplugged. Sign in again.', restart: 'The hotspot was restarted. Sign in again.', limit: 'Another device has taken your place. Sign in again.', replaced: null, blocked: null, off: null },
		error: { password: 'Wrong user name or password.', root: 'Wrong password.', wait: 'Too many wrong passwords. Try again in %s.', busy: 'Too many people are signing in. Try again in a moment.', devices: 'This account is already used on as many devices as it allows.',
			data: 'The data allowance of this account is used up.', expired: 'This account has expired.', guest: 'Guest access is off.', again: 'Guests can continue in %s.', form: 'The page was open for too long. Try again.', token: null,
			device: 'This device was not recognised. Leave the Wi-Fi and join it again.', default_password: 'This is locked because the administrator password of the device is still the default one. Change it first, from a computer on the USB cable.',
			strict: 'Signing in over Wi-Fi is not possible at the moment. Try again in a minute.', blocked: 'This device is blocked.', off: null, internal: 'That did not work. Try again.' }
	},
	zh: {
		title: '登录后即可上网', user: '用户名', password: '密码', sign_in: '登录', or: '或', guest: '以访客身份上网',
		guest_time: '访客可用时长：%s', remember: '在此浏览器上保持登录', strict: '本设备每次重新连接 Wi-Fi 后都需要重新登录。',
		nobody: '目前无法登录，请联系热点的管理员。',
		online: '已可以上网', as_guest: '访客', left: '剩余时间', data: '剩余流量', used: '已用流量', speed: '限速', no_limit: '不限', sign_out: '退出登录',
		free: '此设备无需登录', free_text: '可以直接上网。',
		blocked: '此设备已被禁止使用', blocked_text: '请联系热点的管理员。',
		manage: '管理此设备', manage_text: '请输入本机的管理员密码（用户 root）。验证后，仅当前这台手机或电脑可以在 30 分钟内打开设置页面。',
		root_password: '管理员密码', open: '解锁', back: '返回', managing: '设置页面可用时间还剩 %s', go: '打开设置页面', stop: '重新锁定',
		d: '%d 天', h: '%d 小时', m: '%d 分钟', s: '%d 秒',
		ended: { time: '可用时间已用完。', data: '可用流量已用完。', admin: '管理员已结束本次上网。', account: '账号已变更，请重新登录。', expired: '账号已过有效期。',
			reconnect: '本设备重新连接了 Wi-Fi，请重新登录。', link: '网线曾被拔出，请重新登录。', restart: '热点已重新启动，请重新登录。', limit: '名额已让给另一台设备，请重新登录。', replaced: null, blocked: null, off: null },
		error: { password: '用户名或密码不正确。', root: '密码不正确。', wait: '密码错误次数过多，请在 %s后再试。', busy: '同时登录的人较多，请稍后再试。', devices: '此账号已达到可同时使用的设备数量。',
			data: '此账号的流量已用完。', expired: '此账号已过有效期。', guest: '未开放访客上网。', again: '%s后可再次以访客身份上网。', form: '页面打开时间过长，请再试一次。', token: null,
			device: '无法识别此设备，请断开 Wi-Fi 后重新连接。', default_password: '本机的管理员密码仍是默认密码，因此这里不能使用。请先用 USB 数据线连接电脑修改密码。',
			strict: '目前无法通过 Wi-Fi 登录，请一分钟后再试。', blocked: '此设备已被禁止使用。', off: null, internal: '操作没有成功，请重试。' }
	},
	tr: {
		title: 'İnternete bağlanmak için oturum açın', user: 'Kullanıcı adı', password: 'Parola', sign_in: 'Oturum aç', or: 'veya', guest: 'Misafir olarak devam et',
		guest_time: 'Misafir süresi: %s', remember: 'Bu tarayıcıda oturumum açık kalsın', strict: 'Bu cihaz Wi-Fi ağına her yeniden bağlandığında tekrar oturum açmanız gerekir.',
		nobody: 'Şu anda oturum açılamıyor. Bu erişim noktasını yöneten kişiye başvurun.',
		online: 'İnternete bağlısınız', as_guest: 'Misafir', left: 'Kalan süre', data: 'Kalan veri', used: 'Kullanılan', speed: 'Hız sınırı', no_limit: 'sınırsız', sign_out: 'Oturumu kapat',
		free: 'Bu cihazın oturum açması gerekmez', free_text: 'İnterneti kullanabilirsiniz.',
		blocked: 'Bu cihaz engellendi', blocked_text: 'Bu erişim noktasını yöneten kişiye başvurun.',
		manage: 'Bu cihazı yönet', manage_text: 'Cihazın yönetici parolasını girin (kullanıcı root). Ayar sayfaları yalnızca bu telefon veya bilgisayar için 30 dakika açılır.',
		root_password: 'Yönetici parolası', open: 'Kilidi aç', back: 'Geri', managing: 'Ayar sayfaları %s daha açık', go: 'Ayar sayfalarını aç', stop: 'Yeniden kilitle',
		d: '%d gün', h: '%d sa', m: '%d dk', s: '%d sn',
		ended: { time: 'Süreniz doldu.', data: 'Veri hakkınız doldu.', admin: 'Yönetici oturumunuzu sonlandırdı.', account: 'Hesabınız değiştirildi. Yeniden oturum açın.', expired: 'Hesabınızın süresi doldu.',
			reconnect: 'Bu cihaz Wi-Fi ağına yeniden bağlandı. Yeniden oturum açın.', link: 'Kablo çıkarıldı. Yeniden oturum açın.', restart: 'Erişim noktası yeniden başlatıldı. Yeniden oturum açın.', limit: 'Yerinizi başka bir cihaz aldı. Yeniden oturum açın.', replaced: null, blocked: null, off: null },
		error: { password: 'Kullanıcı adı veya parola yanlış.', root: 'Parola yanlış.', wait: 'Çok fazla yanlış parola girildi. %s sonra yeniden deneyin.', busy: 'Şu anda çok fazla kişi oturum açıyor. Biraz sonra yeniden deneyin.', devices: 'Bu hesap izin verilen sayıda cihazda zaten kullanılıyor.',
			data: 'Bu hesabın veri hakkı doldu.', expired: 'Bu hesabın süresi doldu.', guest: 'Misafir erişimi kapalı.', again: 'Misafirler %s sonra devam edebilir.', form: 'Sayfa çok uzun süre açık kaldı. Yeniden deneyin.', token: null,
			device: 'Bu cihaz tanınmadı. Wi-Fi ağından çıkıp yeniden bağlanın.', default_password: 'Cihazın yönetici parolası hâlâ varsayılan parola olduğu için burası kilitli. Önce USB kablosuyla bağlı bir bilgisayardan parolayı değiştirin.',
			strict: 'Şu anda Wi-Fi üzerinden oturum açılamıyor. Bir dakika sonra yeniden deneyin.', blocked: 'Bu cihaz engellendi.', off: null, internal: 'İşlem başarısız oldu. Yeniden deneyin.' }
	}
};
