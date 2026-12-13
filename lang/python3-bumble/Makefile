include $(TOPDIR)/rules.mk

PKG_NAME:=python3-bumble
PKG_VERSION:=0.0.236
PKG_RELEASE:=1

PKG_SOURCE:=bumble-$(PKG_VERSION)-py3-none-any.whl
PKG_SOURCE_URL:=https://files.pythonhosted.org/packages/py3/b/bumble/
PKG_HASH:=e31b0f9fc49112538638040f38bfb19feefd7a5038340fc33f1607372f342052
PKG_LICENSE:=Apache-2.0 MIT LGPL-2.1-or-later

PYEE_VERSION:=16.1.0
LIBUSB1_VERSION:=3.4.0

include $(INCLUDE_DIR)/package.mk
include $(TOPDIR)/feeds/packages/lang/python/python3-version.mk

define Download/pyee
  FILE:=pyee-$(PYEE_VERSION)-py3-none-any.whl
  URL:=https://files.pythonhosted.org/packages/py3/p/pyee/
  HASH:=45aaa35313906a780c539bd640ffba106d86dd63d3fd46b76d718bd611682995
endef
$(eval $(call Download,pyee))

define Download/libusb1
  FILE:=libusb1-$(LIBUSB1_VERSION)-py3-none-any.whl
  URL:=https://files.pythonhosted.org/packages/py3/l/libusb1/
  HASH:=e83d034e44c3efe1c4599c6281d34bca50a38c12cab3b7b6217d583161a01ffd
endef
$(eval $(call Download,libusb1))

define Package/python3-bumble
  SECTION:=lang
  CATEGORY:=Languages
  SUBMENU:=Python
  TITLE:=Bumble, a Bluetooth host stack in Python
  URL:=https://github.com/google/bumble
  DEPENDS:=+python3-light +python3-asyncio +python3-ctypes +python3-logging \
	+python3-typing-extensions +python3-platformdirs +libusb-1.0
  PKGARCH:=all
endef

define Package/python3-bumble/description
 Bumble's host stack, without its command-line apps and tools (they need more modules), on its
 own pure-Python crypto. With pyee $(PYEE_VERSION) and libusb1 $(LIBUSB1_VERSION) (the Python
 binding of libusb), which OpenWrt doesn't package.
endef

# The wheels, unpacked as they are (pure Python), without Bumble's apps and tools
define Build/Prepare
	mkdir -p $(PKG_BUILD_DIR)/site
	for whl in $(PKG_SOURCE) pyee-$(PYEE_VERSION)-py3-none-any.whl libusb1-$(LIBUSB1_VERSION)-py3-none-any.whl; do \
		python3 -m zipfile -e $(DL_DIR)/$$$$whl $(PKG_BUILD_DIR)/site || exit 1; \
	done
	rm -rf $(PKG_BUILD_DIR)/site/bumble/apps $(PKG_BUILD_DIR)/site/bumble/tools
endef

Build/Compile:=

define Package/python3-bumble/install
	$(INSTALL_DIR) $(1)/usr/lib/python$(PYTHON3_VERSION)/site-packages
	$(CP) $(PKG_BUILD_DIR)/site/* $(1)/usr/lib/python$(PYTHON3_VERSION)/site-packages/
endef

$(eval $(call BuildPackage,python3-bumble))
