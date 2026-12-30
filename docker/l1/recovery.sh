#!/usr/bin/env bash
# Run via the L1 driver, which exports its project-specific dc and L1_DIR.
set -euo pipefail
umask 077
archive=${L1_DIR:?}/archive

sql() {
    dc exec -T -u postgres db psql -XqAt -v ON_ERROR_STOP=1 -U geo -d geov0 -c "$1"
}

wait_for_archive() {
    local name=$1
    for ((i=0; i<120; i++)); do
        [[ -s "$archive/$name.age" ]] && return 0
        sleep 1
    done
    echo "Missing encrypted archive $name" >&2
    sql "SELECT last_archived_wal, last_failed_wal FROM pg_stat_archiver" >&2
    return 1
}

init() {
    mkdir "$archive"
    # Only ciphertext is shared with the PostgreSQL uid in this disposable lab.
    chmod 1777 "$archive"
    for n in 1 2; do
        age-keygen -o "$L1_DIR/key$n"
        age-keygen -y "$L1_DIR/key$n" >> "$L1_DIR/recipients"
    done
    chmod 644 "$L1_DIR/recipients"
}

base() {
    dc exec -T -u postgres db sh -ec '
        export PGPASSWORD="$POSTGRES_PASSWORD"
        pg_basebackup -U geo -h /var/run/postgresql -Ft -X none -c fast -D -
    ' | age -R "$L1_DIR/recipients" > "$archive/.base"
    ln "$archive/.base" "$archive/base.age"
    rm "$archive/.base"
    echo "L1 encrypted base complete"
}

restore() {
    dc stop gw1 gw2 app
    # Switch after the post-target payment. Wait for this segment before shutdown.
    local segment
    segment=$(sql "SELECT pg_walfile_name(pg_switch_wal())")
    wait_for_archive "$segment"
    dc stop db
    echo "L1 archive through $segment"

    # Both identities remain on the host. The first verifies the bytes restored
    # with the second. Only decrypted data enters the new isolated PGDATA.
    stage=$(mktemp -d "$L1_DIR/restore.XXXXXX")
    trap 'rm -f "$stage"/*; rmdir "$stage"' EXIT
    local f name
    for f in "$archive"/*.age; do
        name=$(basename "$f" .age)
        age -d -i "$L1_DIR/key2" "$f" > "$stage/$name"
        age -d -i "$L1_DIR/key1" "$f" | cmp - "$stage/$name"
    done
    echo "L1 both age keys verified"
    sed -i '/^DB_VOLUME=/d' "$L1_DIR/.env"
    printf '\nDB_VOLUME=restored\n' >> "$L1_DIR/.env"
    cat > "$stage/recovery.conf" <<'EOF'

restore_command = 'cp replay/%f %p'
recovery_target_name = 'l1_target'
recovery_target_action = 'promote'
EOF
    tar -C "$stage" -cf - . | dc run --rm -T --no-deps --entrypoint sh db -ec '
        cd "$PGDATA"
        test -z "$(ls -A)"
        mkdir replay
        tar -xf - -C replay
        tar -xf replay/base
        rm replay/base
        cat replay/recovery.conf >> postgresql.auto.conf
        touch recovery.signal
        chmod 700 .
        chown -R postgres:postgres .
    '
    dc up -d --no-deps --wait db
    wait_for_archive 00000002.history
    dc logs --no-color db | grep -F 'recovery stopping at restore point "l1_target"'
    [[ $(sql "SELECT NOT pg_is_in_recovery()") == t ]]
    echo "L1 PITR promoted to timeline 2, app and gateways still stopped"
}

case ${1:-} in
    init) init ;;
    base) base ;;
    target) sql "SELECT pg_create_restore_point('l1_target')" ;;
    restore) restore ;;
    *) echo 'Expected init, base, target or restore' >&2; exit 2 ;;
esac
