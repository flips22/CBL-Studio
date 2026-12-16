#!/bin/sh
# Start CBL Studio in the container.
#   (no arguments)  open the app on port 8080
#   index           rebuild the search and credits indexes (after replacing localcv.db)
#   anything else   passed to the cblstudio command, e.g. "seed /data/CBL-ReadingLists"
set -e

# A ComicVine folder mapped in at /comicvine (say a share of its own, kept out of appdata
# backups): localcv.db is read from there, and the indexes and releases.db built from it
# are kept there too. Your own files (learned.db, the config, exports) stay in /data.
if [ -z "$CBLSTUDIO_LOCALCV_PATH" ] && [ -d /comicvine ]; then
    export CBLSTUDIO_LOCALCV_PATH=/comicvine/localcv.db
fi

# PUID / PGID (e.g. 99 / 100 on Unraid): run as that user, so the files written to /data
# belong to it and not to root. Files already in /data (but not in folders mapped over
# it, such as a library's reading-lists folder) are handed to that user first.
if [ -n "$PUID" ] && [ "$(id -u)" = "0" ]; then
    PGID=${PGID:-$PUID}
    mounts=$(awk '{print $5}' /proc/self/mountinfo)
    chown "$PUID:$PGID" /data
    for f in /data/* /data/.[!.]*; do
        [ -e "$f" ] || continue
        echo "$mounts" | grep -qxF "$f" && continue  # mapped in from elsewhere: leave it alone
        chown -R "$PUID:$PGID" "$f" 2>/dev/null || true
    done
    [ -d /comicvine ] && { chown -R "$PUID:$PGID" /comicvine 2>/dev/null || true; }
    export HOME=/data
    exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups "$0" "$@"
fi

CONFIG=/data/cblstudio.toml

# First start: write a config that points at files in /data.
if [ ! -f "$CONFIG" ]; then
    sed -e 's#^localcv_path = .*#localcv_path = "localcv.db"#' \
        -e 's#^learned_path = .*#learned_path = "learned.db"#' \
        -e 's#^output_dir = .*#output_dir = "output"#' \
        /app/cblstudio.example.toml > "$CONFIG"
    echo "Created $CONFIG. Edit it to change settings (restart the container afterwards)."
fi

LOCALCV=${CBLSTUDIO_LOCALCV_PATH:-$(sed -n 's/^localcv_path *= *"\(.*\)"/\1/p' "$CONFIG" | head -n 1)}
case "$LOCALCV" in
    "") LOCALCV=/data/localcv.db ;;
    /*) ;;
    *) LOCALCV="/data/$LOCALCV" ;;
esac

if [ "$1" = "gui" ]; then
    if [ ! -f "$LOCALCV" ]; then
        echo "No ComicVine database at $LOCALCV yet. Copy localcv.db into the data folder and restart;"
        echo "until then the app opens, but can't match anything."
    elif [ ! -f "$(dirname "$LOCALCV")/cblstudio-index.db" ]; then
        echo "First start with $LOCALCV: building the search and credits indexes (a few minutes) ..."
        cblstudio --config "$CONFIG" index
    fi
    exec cblstudio --config "$CONFIG" gui --host 0.0.0.0 --port 8080 --no-browser
fi

exec cblstudio --config "$CONFIG" "$@"
