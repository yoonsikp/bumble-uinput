include $(TOPDIR)/rules.mk

PKG_NAME:=bumble-uinput
PKG_VERSION:=1
PKG_RELEASE:=2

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
 Adapters that need firmware get it from /lib/firmware, as Linux loads it: Realtek
 (rtl-bt-firmware), Intel (ibt-firmware), Qualcomm (ar3k-firmware, e.g. for a QCNFA222).
endef

define Package/bumble-uinput/conffiles
/etc/config/bumble-uinput
endef

Build/Compile:=

define Package/bumble-uinput/install
	$(CP) ./files/* $(1)/
endef

$(eval $(call BuildPackage,bumble-uinput))
