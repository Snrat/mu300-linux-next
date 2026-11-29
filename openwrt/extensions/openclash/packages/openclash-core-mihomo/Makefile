# The pinned mihomo release binary, installed where OpenClash looks for its Meta core.
# @VERSION@, @FILE@, @URL_DIR@ and @SHA256@ are filled in from recipe.json by build-inner.py,
# so the recipe stays the one place that names the version and the hash.
include $(TOPDIR)/rules.mk

PKG_NAME:=openclash-core-mihomo
PKG_VERSION:=@VERSION@
PKG_RELEASE:=1

PKG_SOURCE:=@FILE@
PKG_SOURCE_URL:=@URL_DIR@
PKG_HASH:=@SHA256@
UNPACK_CMD=gzip -dc $(DL_DIR)/$(PKG_SOURCE) > $(PKG_BUILD_DIR)/clash_meta

PKG_LICENSE:=GPL-3.0-only

include $(INCLUDE_DIR)/package.mk

define Package/openclash-core-mihomo
  SECTION:=net
  CATEGORY:=Network
  TITLE:=mihomo core for OpenClash
  URL:=https://github.com/MetaCubeX/mihomo
  DEPENDS:=@aarch64
endef

define Package/openclash-core-mihomo/description
  The upstream mihomo (Clash.Meta) release binary for linux/arm64, installed as
  /etc/openclash/core/clash_meta where luci-app-openclash expects its Meta core.
endef

define Build/Compile
endef

define Package/openclash-core-mihomo/install
	$(INSTALL_DIR) $(1)/etc/openclash/core
	$(INSTALL_BIN) $(PKG_BUILD_DIR)/clash_meta $(1)/etc/openclash/core/clash_meta
endef

$(eval $(call BuildPackage,openclash-core-mihomo))
