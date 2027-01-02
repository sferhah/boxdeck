# VLC's library is written in C and looks for its Java half by name, and its package doesn't say so.
-keep class org.videolan.libvlc.** { *; }