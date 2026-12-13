include $(TOPDIR)/rules.mk

PKG_NAME:=bumble-uinput
PKG_VERSION:=1
PKG_RELEASE:=1

include $(INCLUDE_DIR)/package.mk

define Package/bumble-uinput
  SECTION:=utils
  CATEGORY:=Utilities
  TITLE:=A Bluetooth LE keyboard or mouse as a uinput device (Bumble, unprivileged, no network)
  DEPENDS:=+python3-bumble +kmod-input-uinput
  USERID:=bumble=388:bumble=388
  PKGARCH:=all
endef

define Package/bumble-uinput/description
 Pair once with /etc/init.d/bumble-uinput pair; from then on the keyboard or mouse is a uinput
 device (superwrt's d0 takes it with all_inputs 1). Bumble (the Bluetooth host stack, in Python) runs as
 the user bumble, without network, on the adapter's raw USB file opened with dropped rights.
 A Realtek chip on its ROM firmware gets its patch if it's installed (rtl8723d-bt-firmware).
endef

define Package/bumble-uinput/conffiles
/etc/config/bumble-uinput
endef

Build/Compile:=

define Package/bumble-uinput/install
	$(CP) ./files/* $(1)/
endef

$(eval $(call BuildPackage,bumble-uinput))
