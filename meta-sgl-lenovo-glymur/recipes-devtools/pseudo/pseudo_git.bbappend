# Host worker only. Backport the stable pseudo-1.9 revision from OE-Core
# scarthgap f8a0c99b3a8130d2ce60ecdec01f0b6c4b79b305. Keep the original
# prebuilt archive, its checksum and the older-glibc-symbols patch.
SRC_URI:remove:class-native = "git://git.yoctoproject.org/pseudo;branch=master;protocol=https"
SRC_URI:prepend:class-native = "git://git.yoctoproject.org/pseudo;branch=pseudo-1.9;protocol=https "
SRCREV:class-native = "e627b0dcb639f387db935fae1f9b93b30cded5e1"
PV:class-native = "1.9.12+git"
