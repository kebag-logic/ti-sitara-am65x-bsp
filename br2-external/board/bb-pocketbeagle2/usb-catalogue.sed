/^usb:v28F9\*$/ {
    n
    s/^ ID_VENDOR_FROM_DATABASE=.*/ ID_VENDOR_FROM_DATABASE=Network capture hardware/
}
/^usb:v28F9p000[13456]\*$/ {
    n
    s/^ ID_MODEL_FROM_DATABASE=[^ ]*/ ID_MODEL_FROM_DATABASE=Network capture adapter/
}
