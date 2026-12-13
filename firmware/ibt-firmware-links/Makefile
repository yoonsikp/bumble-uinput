include $(TOPDIR)/rules.mk

PKG_NAME:=ibt-firmware-links
# The linux-firmware release OpenWrt packages (package/firmware/linux-firmware): the same download
PKG_VERSION:=20260221
PKG_RELEASE:=1
PKG_SOURCE:=linux-firmware-$(PKG_VERSION).tar.xz
PKG_SOURCE_URL:=@KERNEL/linux/kernel/firmware
PKG_HASH:=bd19acc4c1a02548e09d3df67f987fe6e378df735bab138c1d9e917962056d94

include $(INCLUDE_DIR)/package.mk

# OpenWrt's ibt-firmware has linux-firmware's files, not the names WHENCE links to them: e.g.
# many AX201s (variant 19, revision 32) ask for ibt-19-32-4.sfi, a link to ibt-19-0-4.sfi
define Package/ibt-firmware-links
  SECTION:=firmware
  CATEGORY:=Firmware
  TITLE:=Intel Bluetooth firmware: the other names linux-firmware gives its files
  DEPENDS:=+ibt-firmware
  LICENSE:=Redistributable
  PKGARCH:=all
endef

define Build/Prepare
	mkdir -p $(PKG_BUILD_DIR)
	tar -xJf $(DL_DIR)/$(PKG_SOURCE) -C $(PKG_BUILD_DIR) --strip-components=1 linux-firmware-$(PKG_VERSION)/WHENCE
endef

Build/Compile:=

define Package/ibt-firmware-links/install
	$(INSTALL_DIR) $(1)/lib/firmware/intel
	grep '^Link: intel/ibt' $(PKG_BUILD_DIR)/WHENCE | while read -r _ link _ target; do \
		$(LN) "$$$$target" "$(1)/lib/firmware/$$$$link"; done
endef

$(eval $(call BuildPackage,ibt-firmware-links))
