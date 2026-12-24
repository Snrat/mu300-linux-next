# SPDX-License-Identifier: MIT
# The sign-in extension (docs/PORTAL-EXTENSION.zh-CN.md), built from openwrt/extensions/fusion-portal/recipe.json.
# Only files are installed, so this is package.mk and not luci.mk, which would compile luci-base and its C helpers first.
include $(TOPDIR)/rules.mk

PKG_NAME:=luci-app-fusion-portal
PKG_VERSION:=1.0.0
PKG_RELEASE:=5
PKG_LICENSE:=MIT

include $(INCLUDE_DIR)/package.mk

define Package/luci-app-fusion-portal
  SECTION:=luci
  CATEGORY:=LuCI
  SUBMENU:=3. Applications
  TITLE:=Sign-in page and accounts for the hotspot
  URL:=https://github.com/Snrat/mu300-linux-next
  PKGARCH:=all
  # all in the released images. "any version" makes them extra dependencies: the extension SDK has none of them to build
  EXTRA_DEPENDS:=luci-base (>=0), rpcd (>=0), uhttpd (>=0), nftables-json (>=0), openssl-util (>=0), ucode (>=0), \
	ucode-mod-digest (>=0), ucode-mod-fs (>=0), ucode-mod-log (>=0), ucode-mod-nl80211 (>=0), \
	ucode-mod-rtnl (>=0), ucode-mod-socket (>=0), ucode-mod-ubus (>=0), ucode-mod-uci (>=0), ucode-mod-uloop (>=0)
endef

define Package/luci-app-fusion-portal/description
  Devices on the hotspot sign in with an account or as a guest before they get online. Accounts, limits and the
  devices that are online are managed in LuCI.
endef

# accounts and settings; it holds password hashes
define Package/luci-app-fusion-portal/conffiles
/etc/config/fusion_portal
endef

define Build/Compile
endef

define Package/luci-app-fusion-portal/install
	$(INSTALL_DIR) $(1)/www $(1)/usr/lib/lua/luci/i18n
	$(CP) ./htdocs/* $(1)/www/
	$(CP) ./root/* $(1)/
	$(CP) ./lmo/*.lmo $(1)/usr/lib/lua/luci/i18n/
	# whatever the checkout made of the modes; ubusd ignores a permission file that is executable
	find $(1) -type d -exec chmod 0755 {} +
	find $(1) -type f -exec chmod 0644 {} +
	chmod 0755 $(1)/etc/init.d/fusion-portal $(1)/usr/libexec/fusion-portald $(1)/usr/share/fusion-portal/www/cgi/portal
	chmod 0600 $(1)/etc/config/fusion_portal
endef

# as luci.mk does; also after an update: the menu, the permissions and the pages may have changed
define Package/luci-app-fusion-portal/postinst
#!/bin/sh
[ -n "$${IPKG_INSTROOT}" ] || {
	rm -f /tmp/luci-indexcache.*
	rm -rf /tmp/luci-modulecache/
	/etc/init.d/rpcd reload 2>/dev/null
}
exit 0
endef

# only when the package is removed, not when it is updated: nothing of it may go on limiting the internet
define Package/luci-app-fusion-portal/prerm
#!/bin/sh
[ -n "$${IPKG_INSTROOT}" ] || /etc/init.d/fusion-portal forget
exit 0
endef

$(eval $(call BuildPackage,luci-app-fusion-portal))
