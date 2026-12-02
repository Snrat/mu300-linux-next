# The pinned mihomo release binary (the same file as the OpenClash extension's core), installed as
# /usr/bin/mihomo, where nikki's init script runs it (PROG="/usr/bin/mihomo"). It provides the virtual
# package mihomo that nikki depends on, in place of upstream's source-built mihomo-meta variant.
# @VERSION@, @FILE@, @URL_DIR@ and @SHA256@ are filled in from recipe.json by build-inner.py,
# so the recipe stays the one place that names the version and the hash.
include $(TOPDIR)/rules.mk

PKG_NAME:=nikki-core-mihomo
PKG_VERSION:=@VERSION@
PKG_RELEASE:=1

PKG_SOURCE:=@FILE@
PKG_SOURCE_URL:=@URL_DIR@
PKG_HASH:=@SHA256@
UNPACK_CMD=gzip -dc $(DL_DIR)/$(PKG_SOURCE) > $(PKG_BUILD_DIR)/mihomo

PKG_LICENSE:=GPL-3.0-only

include $(INCLUDE_DIR)/package.mk

define Package/nikki-core-mihomo
  SECTION:=net
  CATEGORY:=Network
  TITLE:=mihomo core for Nikki
  URL:=https://github.com/MetaCubeX/mihomo
  DEPENDS:=@aarch64 +ca-bundle +ip-full +kmod-inet-diag +kmod-tun
  PROVIDES:=mihomo
endef

define Package/nikki-core-mihomo/description
  The upstream mihomo (Clash.Meta) release binary for linux/arm64, installed as
  /usr/bin/mihomo where nikki expects its core. Its dependencies are those of
  upstream's mihomo-meta package.
endef

define Build/Compile
endef

define Package/nikki-core-mihomo/install
	$(INSTALL_DIR) $(1)/usr/bin
	$(INSTALL_BIN) $(PKG_BUILD_DIR)/mihomo $(1)/usr/bin/mihomo
endef

$(eval $(call BuildPackage,nikki-core-mihomo))
