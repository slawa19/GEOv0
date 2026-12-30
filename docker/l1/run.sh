#!/usr/bin/env bash
# Run from the checkout root. Only the disposable geo059 Compose project is used.
set -euo pipefail
umask 077
export L1_DIR="$PWD/.local-run/geo059"
export L1_COMPOSE="$PWD/docker/l1/compose.yaml"
dc() { docker compose --env-file "$L1_DIR/.env" -p geo059 -f "$L1_COMPOSE" "$@"; }
export -f dc
passport() { python3 docker/l1/passport.py "$@"; }
recovery() { bash docker/l1/recovery.sh "$@"; }
ledger() { dc exec -T app python /run/l1/verify_ledger.py "$@"; }

logs() {
    local svc id snapshot
    mkdir -p "$L1_DIR/snapshots"
    for svc in "$@"; do
        id=$(dc ps -aq "$svc")
        snapshot="$L1_DIR/snapshots/$svc-$id"
        docker logs --timestamps "$id" > "$snapshot" 2>&1
        test -s "$snapshot"
        LC_ALL=C sort "$L1_DIR/snapshots/$svc-"* > "$L1_DIR/$svc.log"
        if grep -Eq '198\.51\.100\.|L1-Ledger-UA|device_info|L1-secret|380001234567|4111111111111111' "$L1_DIR/$svc.log"; then
            echo "Privacy marker in $svc" >&2
            return 1
        fi
    done
}
up() {
    mkdir -p .local-run
    mkdir "$L1_DIR"
    passport init
    recovery init
    if [[ ${1:-} == bake ]]; then
        # Compose names the app image after the fixed project and service.
        docker buildx bake -f delivery/docker-bake.hcl --load --set geo.tags=geo059-app:latest
        local baked_id
        baked_id=$(docker image inspect -f '{{.Id}}' geo059-app:latest)
        dc build db
        dc up -d --no-build --wait
        test "$(docker inspect -f '{{.Image}}' "$(dc ps -q app)")" = "$baked_id"
    else
        dc up -d --build --wait
    fi
    dc images --format json > "$L1_DIR/images.json"
    ledger seed
    passport check 1 2
    echo "Connection: $L1_DIR/connection.json"
}
rotate() {
    logs gw1 gw2 app
    dc stop gw1
    passport rotate
    dc up -d --no-deps --force-recreate --wait app
    passport check 2
}
restore() {
    logs gw1 gw2 app
    recovery restore
    sed -i 's/^CLEARING_PERIODIC_ENABLED=true$/CLEARING_PERIODIC_ENABLED=false/' "$L1_DIR/.env"
    dc up -d --no-deps --wait app
}
resume() {
    ledger integrity
    echo "verify/status/summary healthy, no hold, periodic clearing paused"
    logs app
    passport epoch
    sed -i 's/^CLEARING_PERIODIC_ENABLED=false$/CLEARING_PERIODIC_ENABLED=true/' "$L1_DIR/.env"
    dc up -d --wait app
    dc up -d --wait gw1 gw2
    passport check 1 2
}
probe() {
    local svc n
    for svc in db redis app gw1 gw2; do
        docker inspect -f '{{json .HostConfig.PortBindings}}' "$(dc ps -q "$svc")" |
            python3 -c 'import json, sys
ports = json.load(sys.stdin) or {}
if sys.argv[1] in ("db", "redis"):
    assert not ports
else:
    assert len(ports) == 1 and all(p["HostIp"] == "127.0.0.1" for ps in ports.values() for p in ps)' "$svc"
    done
    dc exec -T app python -c 'import sys
args = open("/proc/1/cmdline", "rb").read().split(b"\0")
assert {b"--no-proxy-headers", b"--no-access-log"} <= set(args)'
    # The internal admin seed and the browser have separate identities.
    # Compare counter deltas, independent of existing keys and minute boundaries.
    counts() {
        dc exec -T redis redis-cli --raw EVAL \
            "local t={} for _,k in ipairs(redis.call('keys','rl:*')) do table.insert(t,k..':'..redis.call('get',k)) end return t" 0
    }
    counts > "$L1_DIR/before"
    for n in 1 2; do
        curl -fsS --noproxy '*' --cacert "$L1_DIR/tls.crt" --max-time 10 \
            --resolve gw1.localhost:18461:127.0.0.1 -H "X-Forwarded-For: 198.51.100.$n" \
            -A 'L1-Ledger-UA' -o /dev/null \
            'https://gw1.localhost:18461/api/v1/hub-info?device_info=L1-secret&tel=380001234567&card=4111111111111111'
    done
    counts > "$L1_DIR/now"
    awk -F: 'FILENAME == ARGV[1] {old[$2 FS $3]=$4; next}
        $4 > old[$2 FS $3] {delta[$2]+=$4-old[$2 FS $3]}
        END {for (key in delta) if (length(key)==32 && delta[key]==2) ok++
             if (ok != 1) {print "Expected one rate identity with +2 requests"; exit 1}}' \
        "$L1_DIR/before" "$L1_DIR/now"
    echo 'Loopback ports, Uvicorn flags and shared client rate identity OK'
}
test_all() {
    up bake
    dc exec -T app python -c 'from pathlib import Path
assert {p.name for p in Path("scripts").iterdir()} == {
    "reconcile_debts.py", "take_reconciliation_baseline.py"
}
assert Path("fixtures/simulator/scenario.schema.json").is_file()
assert any(Path("fixtures/simulator").glob("*/scenario.json"))
for path in ("fixtures/simulator/_archive", "fixtures/simulator/negative", "admin-ui", "simulator-ui", "tests"):
    assert not Path(path).exists(), path'
    dc exec -T app python scripts/take_reconciliation_baseline.py --all
    probe
    ledger ring > "$L1_DIR/ring.json"
    rotate
    ledger read2 < "$L1_DIR/ring.json"
    dc up -d --no-deps --wait gw1
    passport check 1 2
    dc stop gw2
    ledger read1 < "$L1_DIR/ring.json"
    dc up -d --no-deps --wait gw2
    recovery base
    recovery target
    ledger after < "$L1_DIR/ring.json" > "$L1_DIR/after.json"
    ledger cross < "$L1_DIR/after.json"
    restore
    ledger verify < "$L1_DIR/after.json"
    resume
    logs gw1 gw2 app
    echo 'L1 isolated hub drill passed'
}
case ${1:-} in
    up|rotate|restore|resume) "$1" ;;
    logs) logs gw1 gw2 app ;;
    base|target) recovery "$1" ;;
    return-gw1) dc up -d --no-deps --wait gw1; passport check 1 2 ;;
    down)
        dc down -v
        # Retain logs and private test evidence without reusing the previous database.
        mv "$L1_DIR" "$L1_DIR.finished-$(date +%s%N)"
        ;;
    test) test_all ;;
    *) echo "Expected up, rotate, return-gw1, base, target, restore, resume, logs, test or down" >&2; exit 2 ;;
esac
