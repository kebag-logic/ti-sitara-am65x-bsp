#!/bin/sh
# First-boot identity and access configuration. Persistent inputs are owner-controlled.
# ROOT and SOC_ID_FILE are host-test hooks; production uses the AM62x eFuse.
set -eu
ROOT=${ROOT:-}
DATA=${PERSIST_DIR:-$ROOT/data}
RUN=$ROOT/run/avb
umask 077
mkdir -p "$RUN"

identity() {
    local_env=$DATA/etc/avb/local.env
    # Keep explicit empty settings, including an intentionally unaddressed USB port.
    [ ! -r "$local_env" ] || . "$local_env"
    if [ -z "${TDM8_SERIAL:-}" ] || [ -z "${TDM8_ECM_DEV_ADDR:-}" ] ||
       [ -z "${TDM8_ECM_HOST_ADDR:-}" ] || [ -z "${AVB_JOURNAL:-}" ]; then
        if [ -n "${SOC_ID_FILE:-}" ]; then
            soc=$(cat "$SOC_ID_FILE")
        else
            # k3-am62-wakeup.dtsi:11-17,30-32: eFuse registers at 0x43000200.
            # am65-cpsw-nuss.c:3731-3753 reads the same immutable MAC identifier.
            lo=$(devmem 0x43000200 32) || return 1
            hi=$(devmem 0x43000204 32) || return 1
            soc=$(printf '%04x%08x' "$((hi & 65535))" "$((lo))")
        fi
        case "$soc" in ''|000000000000|ffffffffffff|*[!0-9a-fA-F]*)
            echo 'Cannot read a valid SoC identifier' >&2; return 1 ;;
        esac
        hash=$(printf 'bosphorus-v1:%s' "$(printf '%s' "$soc" | tr A-F a-f)" | sha256sum)
        hash=${hash%% *}
        ident=$(printf '%.12s' "$hash")
        first=$(printf '%.2s' "$hash")
        first=$(printf '%02x' "$(( (0x$first | 2) & 254 ))")
        suffix=$(printf '%s' "$hash" | cut -c3-10 | sed 's/../:&/g')
        if [ -z "${TDM8_SERIAL:-}" ]; then
            model=$(sed -n 's/^entity_model_id=0[xX]//p' "$ROOT/etc/milan/entity.conf" | tr a-f A-F)
            case "$model" in ''|*[!0-9A-F]*) echo 'Invalid entity model for USB serial' >&2; return 1;; esac
            [ "${#model}" = 16 ] || return 1
            TDM8_SERIAL=$model-$ident
        fi
        TDM8_ECM_DEV_ADDR=${TDM8_ECM_DEV_ADDR:-$first$suffix:00}
        TDM8_ECM_HOST_ADDR=${TDM8_ECM_HOST_ADDR:-$first$suffix:01}
        # The non-model prefix preserves this path in the existing journal selector.
        AVB_JOURNAL=${AVB_JOURNAL:-$DATA/milan/journal-soc-$ident.bin}
    fi
    TDM8_USB0_IP=${TDM8_USB0_IP:-}
    # Owner input is trusted shell, but generated output must remain valid shell.
    for value in "$TDM8_SERIAL" "$TDM8_ECM_DEV_ADDR" "$TDM8_ECM_HOST_ADDR" "$AVB_JOURNAL" "$TDM8_USB0_IP"; do
        case "$value" in *[!a-zA-Z0-9_./:+-]*) echo 'Invalid identity value' >&2; return 1 ;; esac
    done
    {
        printf "TDM8_SERIAL='%s'\n" "$TDM8_SERIAL"
        printf "TDM8_ECM_DEV_ADDR='%s'\n" "$TDM8_ECM_DEV_ADDR"
        printf "TDM8_ECM_HOST_ADDR='%s'\n" "$TDM8_ECM_HOST_ADDR"
        printf "TDM8_USB0_IP='%s'\n" "$TDM8_USB0_IP"
        printf "AVB_JOURNAL='%s'\n" "$AVB_JOURNAL"
    } > "$RUN/identity.env"
    # A hard link publishes a complete file without replacing an owner's file.
    if [ ! -e "$local_env" ] && mkdir -p "${local_env%/*}" 2>/dev/null; then
        tmp=$(mktemp "${local_env%/*}/.identity.XXXXXX" 2>/dev/null) || tmp=
        if [ -n "$tmp" ]; then
            if cat "$RUN/identity.env" > "$tmp"; then
                ln "$tmp" "$local_env" 2>/dev/null || true
            fi
            rm -f "$tmp"
        fi
    fi
}

keys() {
    keydir=$DATA/etc/ssh
    # If persistence is unavailable, the board remains usable until the next boot.
    if ! mkdir -p "$keydir" 2>/dev/null || ! touch "$keydir/.write-test" 2>/dev/null; then
        keydir=$ROOT/run/ssh
        mkdir -p "$keydir"
        echo 'SSH keys are temporary: persistent storage is unavailable' >&2
    else
        rm -f "$keydir/.write-test"
    fi
    chmod 0700 "$keydir"
    mkdir -p "$ROOT/etc/ssh"
    for type in rsa ecdsa ed25519; do
        key=$keydir/ssh_host_${type}_key
        if [ ! -s "$key" ]; then
            ssh-keygen -q -t "$type" -N '' -f "$key"
        fi
        chmod 0600 "$key"
        ln -sfn "$key" "$ROOT/etc/ssh/ssh_host_${type}_key"
        ln -sfn "$key.pub" "$ROOT/etc/ssh/ssh_host_${type}_key.pub"
    done
}

network() {
    if [ -r "$DATA/etc/network/interfaces.d/local" ]; then
        cp "$DATA/etc/network/interfaces.d/local" "$ROOT/etc/network/interfaces"
    fi
}

# The owner's hostname. S00hostname applies it alone before syslogd, which tags
# every line with the hostname it started with.
host_name() {
    if [ -r "$DATA/etc/hostname" ]; then
        name=$(cat "$DATA/etc/hostname")
        case "$name" in ''|*[!a-zA-Z0-9.-]*) echo 'Invalid hostname override' >&2 ;;
        *) printf '%s\n' "$name" > "$ROOT/etc/hostname"
           [ -n "$ROOT" ] || hostname "$name" ;;
        esac
    fi
}

case "${1:-all}" in
hostname) host_name ;;
identity) identity ;;
network) network ;;
keys) keys ;;
access) keys; network; host_name ;;
all) identity; keys; network; host_name ;;
*) exit 2 ;;
esac
