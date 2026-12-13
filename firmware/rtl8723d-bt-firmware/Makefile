include $(TOPDIR)/rules.mk

PKG_NAME:=rtl8723d-bt-firmware
# The linux-firmware release OpenWrt packages (package/firmware/linux-firmware): the same download
PKG_VERSION:=20260221
PKG_RELEASE:=1
PKG_SOURCE:=linux-firmware-$(PKG_VERSION).tar.xz
PKG_SOURCE_URL:=@KERNEL/linux/kernel/firmware
PKG_HASH:=bd19acc4c1a02548e09d3df67f987fe6e378df735bab138c1d9e917962056d94
PKG_LICENSE_FILES:=LICENCE.rtlwifi_firmware.txt

include $(INCLUDE_DIR)/package.mk

define Package/rtl8723d-bt-firmware
  SECTION:=firmware
  CATEGORY:=Firmware
  TITLE:=RealTek RTL8723D Bluetooth firmware (patch and config, for bumble-uinput)
  LICENSE:=Redistributable
  PKGARCH:=all
endef

# Only these files out of the release
define Build/Prepare
	mkdir -p $(PKG_BUILD_DIR)
	tar -xJf $(DL_DIR)/$(PKG_SOURCE) -C $(PKG_BUILD_DIR) --strip-components=1 \
		linux-firmware-$(PKG_VERSION)/rtl_bt/rtl8723d_fw.bin linux-firmware-$(PKG_VERSION)/rtl_bt/rtl8821c_config.bin \
		linux-firmware-$(PKG_VERSION)/LICENCE.rtlwifi_firmware.txt
endef

Build/Compile:=

define Package/rtl8723d-bt-firmware/install
	$(INSTALL_DIR) $(1)/lib/firmware/rtl_bt
	$(INSTALL_DATA) $(PKG_BUILD_DIR)/rtl_bt/rtl8723d_fw.bin $(PKG_BUILD_DIR)/rtl_bt/rtl8821c_config.bin \
		$(1)/lib/firmware/rtl_bt/
	# linked as linux-firmware's WHENCE does: the 8723D's config is the 8821C's
	$(LN) rtl8821c_config.bin $(1)/lib/firmware/rtl_bt/rtl8723d_config.bin
endef

$(eval $(call BuildPackage,rtl8723d-bt-firmware))
