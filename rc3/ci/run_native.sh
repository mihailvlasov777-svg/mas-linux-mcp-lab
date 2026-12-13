#!/usr/bin/env bash
# Disposable public GitHub-hosted Ubuntu runner only. No deployment, no secrets.
set -Eeuo pipefail
trap 'printf "RC3_CI_FAILURE_LINE=%s\n" "$LINENO" >&2' ERR
mode=${1:?}
[[ "$mode" == expiry || "$mode" == crash ]]
test "${GITHUB_ACTIONS:-}" = true
test "${RUNNER_ENVIRONMENT:-}" = github-hosted
test "${PUBLIC_REPO:-}" = true
test "${EVENT_NAME:-}" = workflow_dispatch
test "$(id -u)" -ne 0
test "$(cat /proc/1/comm)" = systemd
test "$(stat -fc %T /sys/fs/cgroup)" = cgroup2fs
py=/opt/hostedtoolcache/Python/3.14.10/x64/bin/python3.14
stage=/var/lib/mas-rc3-ci-files
state=/var/lib/mas-rc3-ci-state
unit=mas-rc3-stack.service
venv=$stage/venv
source_dir="$GITHUB_WORKSPACE/rc3"
sudo -n true
# Pin the observed native executables. This is not a full supply-chain attestation.
echo 'ee456eb76dd1a7a1b86a41a8002901f24a7b7ae9ca89ea8ceae77dc5a9f94cba  /opt/hostedtoolcache/Python/3.14.10/x64/bin/python3.14' | sha256sum -c -
echo '6fa7bcff852a5498e63940784fb42f1419e7a54ac4272ea470bec9c46f2fb254  /usr/sbin/nginx' | sha256sum -c -
test "$(dpkg-query -W -f='${Version}' nginx)" = '1.24.0-2ubuntu7.21'
"$py" -I -B --version
systemd --version | head -n 1
getconf GNU_LIBC_VERSION
nginx -v 2>&1
printf 'NATIVE_RUNNER %s/%s\n' "${ImageOS:-unknown}" "${ImageVersion:-unknown}"
printf 'WORKFLOW_SHA256 '; sha256sum "$GITHUB_WORKSPACE/.github/workflows/rc3-integrated.yml"
"$py" -I -B "$source_dir/ci/verify_inputs.py"
wheels=$(mktemp -d "$RUNNER_TEMP/rc3-wheels.XXXXXXXX")
"$py" -I -B -m pip --isolated --disable-pip-version-check --no-input --no-cache-dir download --index-url https://pypi.org/simple --no-deps --only-binary=:all: --require-hashes -r "$source_dir/lab/requirements-linux.lock" -d "$wheels"
"$py" -I -B "$source_dir/ci/verify_inputs.py" "$wheels"
# Fixed, empty, root-controlled locations. No arbitrary path input to elevated tools.
for dir in /var /var/lib; do
  test -d "$dir" && test ! -L "$dir"
  test "$(stat -c '%u %a' "$dir")" = '0 755'
done
for dir in "$stage" "$state"; do test ! -e "$dir" && test ! -L "$dir"; done
sudo -n install -d -o root -g root -m 0755 "$stage" "$stage/lab" "$stage/ingress" "$stage/ci" "$stage/wheels"
sudo -n install -d -o root -g root -m 0700 "$state"
while read -r hash path; do
  sudo -n install -o root -g root -m 0444 "$source_dir/$path" "$stage/$path"
done < "$source_dir/SHA256SUMS.txt"
sudo -n install -o root -g root -m 0444 "$source_dir/SHA256SUMS.txt" "$stage/SHA256SUMS.txt"
for wheel in "$wheels"/*.whl; do sudo -n install -o root -g root -m 0444 "$wheel" "$stage/wheels/$(basename "$wheel")"; done
(cd "$stage" && sha256sum -c SHA256SUMS.txt)
# No candidate Python code runs as root. Install public hash-pinned dependencies as runner UID,
# in an offline service. Source and wheels remain root-owned/read-only.
sudo -n install -d -o "$(id -u)" -g "$(id -g)" -m 0755 "$venv"
base=(--quiet --wait --pipe --collect --property=Type=exec --property=PrivateNetwork=yes --property=PrivateTmp=yes --property=ProtectSystem=strict --property=ProtectHome=yes --property=ProtectControlGroups=yes --property=NoNewPrivileges=yes --property=KillMode=control-group --property=Restart=no --property=TasksMax=128 --property=MemoryMax=1G --property=RuntimeMaxSec=180s --property=TimeoutStopSec=2s --property=WorkingDirectory=/tmp)
clean=(/usr/bin/env -i PATH=/usr/bin:/usr/sbin:/bin HOME=/tmp LANG=C.UTF-8 PIP_CONFIG_FILE=/dev/null MAS_LAB_MODE=local)
prep() {
  sudo -n systemd-run "${base[@]}" --uid="$(id -u)" --gid="$(id -g)" --property="ReadWritePaths=$venv" "${clean[@]}" "$@"
}
prep "$py" -I -B -m venv "$venv"
prep "$venv/bin/python" -I -B -m pip --isolated --disable-pip-version-check --no-input --no-cache-dir install --no-index --no-deps --only-binary=:all: --require-hashes --no-compile --find-links "$stage/wheels" -r "$stage/lab/requirements-linux.lock"
sudo -n chown -R --no-dereference root:root "$venv"
sudo -n chmod -R go-w "$venv"
run_offline() {
  sudo -n systemd-run "${base[@]}" --property=DynamicUser=yes "${clean[@]}" "$venv/bin/python" -I -B "$@"
}
run_offline -m pip --isolated --disable-pip-version-check check
run_offline "$stage/lab/sdk_child.py" inventory
if [[ "$mode" == expiry ]]; then
  for test_mode in sdk loopback logging regression; do
    run_offline "$stage/lab/sdk_child.py" "$test_mode"
    echo "RC3_OFFLINE_${test_mode^^}_PASS"
  done
  run_offline "$stage/ingress/test_nginx_loopback.py"
  echo RC3_NGINX_NATIVE_PASS
fi
# Durable, one-shot admission belongs to the CI administrator, not the service UID.
# Retain marker until GitHub discards the VM, even after failure. No restart or rearm.
sudo -n mkdir -m 0700 "$state/consumed"
sudo -n sync -f "$state"
if sudo -n mkdir -m 0700 "$state/consumed" 2>/dev/null; then exit 1; fi
sudo -n test -d "$state/consumed"
echo RC3_ADMISSION_CONSUMED_PASS
cleanup(){
  local rc=$?
  if [[ "$rc" -ne 0 ]]; then
    sudo -n systemctl show "$unit" -p Result -p ActiveState -p SubState -p ExecMainStatus 2>/dev/null || true
    sudo -n journalctl -u "$unit" --no-pager -o cat 2>/dev/null | grep -E '^MANAGED_STACK_REFUSED [A-Za-z]+$|^MANAGED_LEASE_CLOSED$' || true
  fi
  sudo -n systemctl stop "$unit" >/dev/null 2>&1 || true
  return "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
read -r wall_end lease_start lease_end < <(/usr/bin/python3 -I -B -c 'import time; n=time.clock_gettime_ns(time.CLOCK_BOOTTIME); print(int(time.time())+60,n,n+60_000_000_000)')
lease_env=(MAS_LAB_MODE=local MAS_LAB_BUILD=eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee MAS_LAB_HOST=127.0.0.1:18082 "MAS_LAB_EXPIRES_UNIX=$wall_end" "MAS_LAB_LEASE_END_NS=$lease_end")
# Direct managed entrypoint must refuse outside the fixed private systemd unit.
if timeout 5s /usr/bin/env -i PATH=/usr/bin:/bin LANG=C.UTF-8 "${lease_env[@]}" "$venv/bin/python" -I -B "$stage/lab/serve_local.py" > "$RUNNER_TEMP/rc3-direct.log" 2>&1; then exit 1; fi
grep -q UNIT_REQUIRED "$RUNNER_TEMP/rc3-direct.log"
echo RC3_DIRECT_MANAGED_REFUSED_PASS
# Unit's main process owns no privileged resources. systemd owns both listeners and descendants.
sudo -n systemd-run --quiet --unit="$unit" --property=Type=exec --property=DynamicUser=yes --property=PrivateNetwork=yes --property=PrivateTmp=yes --property=ProtectSystem=strict --property=ProtectHome=yes --property=ProtectControlGroups=yes --property=NoNewPrivileges=yes --property=KillMode=control-group --property=Restart=no --property=RuntimeMaxSec=55s --property=TimeoutStopSec=1s --property=SendSIGKILL=yes --property=TasksMax=64 --property=MemoryMax=512M --property=LimitNOFILE=64 --property=RuntimeDirectory=mas-rc3-runtime --property=RuntimeDirectoryMode=0700 --property=WorkingDirectory=/run/mas-rc3-runtime --property=StandardOutput=journal --property=StandardError=journal /usr/bin/env -i PATH=/usr/bin:/bin LANG=C.UTF-8 "${lease_env[@]}" "$venv/bin/python" -I -B "$stage/lab/managed_stack.py"
ready=0
for i in {1..50}; do
  main=$(sudo -n systemctl show "$unit" -p MainPID --value)
  cg=$(sudo -n systemctl show "$unit" -p ControlGroup --value)
  if [[ "$main" =~ ^[1-9][0-9]*$ && "$cg" == "/system.slice/$unit" ]] && test -f "/sys/fs/cgroup$cg/cgroup.procs"; then
    mapfile -t pids < <(sudo -n cat "/sys/fs/cgroup$cg/cgroup.procs")
    sockets=$(sudo -n nsenter --target "$main" --net -- ss -H -ltn | awk '{print $4}' | sort)
    if [[ ${#pids[@]} -ge 3 && "$sockets" == $'127.0.0.1:18081\n127.0.0.1:18082' ]]; then ready=1;break;fi
  fi
  sleep .2
done
test "$ready" -eq 1
for pair in KillMode:control-group Restart:no PrivateNetwork:yes DynamicUser:yes; do
  test "$(sudo -n systemctl show "$unit" -p "${pair%%:*}" --value)" = "${pair#*:}"
done
test "$(sudo -n nsenter --target "$main" --net -- ip -o link show | awk -F': ' '{print $2}')" = lo
worker_uid=$(awk '/^Uid:/{print $2}' "/proc/$main/status")
worker_gid=$(awk '/^Gid:/{print $2}' "/proc/$main/status")
test "$worker_uid" -ne 0
for pid in "${pids[@]}"; do test "$(awk '/^Uid:/{print $2}' "/proc/$pid/status")" -eq "$worker_uid"; done
sudo -n setpriv --reuid="$worker_uid" --regid="$worker_gid" --clear-groups /usr/bin/python3 -I -B -c 'import os,sys; assert os.getuid()==int(sys.argv[1]); assert not os.access("/var/lib/mas-rc3-ci-state",os.W_OK|os.X_OK)' "$worker_uid"
echo RC3_PRIVATE_STACK_ADMISSION_ROLE_PASS
# Observer joins only the private network namespace, then drops to the runner UID.
# No external traffic or privileged client. Both tools must work via exact ingress.
sudo -n nsenter --target "$main" --net -- /usr/sbin/runuser -u "$(id -un)" -- /usr/bin/env -i PATH=/usr/bin:/bin LANG=C.UTF-8 HOME=/tmp "$venv/bin/python" -I -B "$stage/lab/test_managed_client.py"
# Capture current cgroup members before intentional termination.
mapfile -t pids < <(sudo -n cat "/sys/fs/cgroup$cg/cgroup.procs")
if [[ "$mode" == crash ]]; then sudo -n systemctl kill --kill-whom=main --signal=SIGKILL "$unit"; fi
while sudo -n systemctl is-active --quiet "$unit" || [[ "$(sudo -n systemctl show "$unit" -p SubState --value)" == stop* ]]; do
  now=$(/usr/bin/python3 -I -B -c 'import time; print(time.clock_gettime_ns(time.CLOCK_BOOTTIME))')
  test "$now" -lt "$lease_end"
  sleep .2
done
now=$(/usr/bin/python3 -I -B -c 'import time; print(time.clock_gettime_ns(time.CLOCK_BOOTTIME))')
test "$now" -lt "$lease_end"
result=$(sudo -n systemctl show "$unit" -p Result --value)
if [[ "$mode" == expiry ]]; then
  [[ "$result" == success || "$result" == timeout ]]
  test "$((now-lease_start))" -ge 45000000000
else test "$result" = signal; fi
for pid in "${pids[@]}"; do test ! -e "/proc/$pid"; done
if test -e "/sys/fs/cgroup$cg/cgroup.procs"; then test -z "$(sudo -n cat "/sys/fs/cgroup$cg/cgroup.procs")"; fi
sleep 2
test "$(sudo -n systemctl show "$unit" -p MainPID --value)" = 0
test "$(sudo -n systemctl show "$unit" -p NRestarts --value)" = 0
sudo -n test -d "$state/consumed"
if sudo -n mkdir -m 0700 "$state/consumed" 2>/dev/null; then exit 1; fi
# Inspect actual unit journal but do not publish raw canary-bearing output on failure.
sudo -n journalctl -u "$unit" --no-pager -o cat > "$RUNNER_TEMP/rc3-journal.log"
grep -q '"tool": "mas_lab_health"' "$RUNNER_TEMP/rc3-journal.log"
grep -q '"tool": "mas_lab_cpl"' "$RUNNER_TEMP/rc3-journal.log"
if grep -Fq MAS_RC3_SYNTHETIC_9B1C "$RUNNER_TEMP/rc3-journal.log"; then echo RC3_LOG_CANARY_FAIL; exit 1;fi
echo RC3_JOURNAL_CANARY_PASS
printf 'RC3_%s_CGROUP_CLEANUP_NO_RESTART_PASS\n' "${mode^^}"
echo 'SCOPE: private synthetic native CI; public deployment NO_GO; reboot, disk rollback, TLS, provider isolation and external client NOT_TESTED'
