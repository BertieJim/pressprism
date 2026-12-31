#!/bin/zsh
# Nightly promo packet: headless Claude builds 3 post hooks + screenshots and
# emails them (see scripts/daily-hook-prompt.md). Fired by launchd at 21:02 JST
# (~/Library/LaunchAgents/com.pressprism.dailyhook.plist); logs land in
# output/daily-hook.log via the plist's StandardOut/ErrPath.
export PATH=/opt/homebrew/bin:/Users/bbtiger/.local/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin
cd /Users/bbtiger/cc/headlines || exit 1
echo "=== daily-hook run $(date '+%Y-%m-%d %H:%M:%S %Z') ==="
claude -p "$(cat scripts/daily-hook-prompt.md)" \
  --model claude-sonnet-5 \
  --permission-mode bypassPermissions
rc=$?
echo "=== exit $rc $(date '+%Y-%m-%d %H:%M:%S %Z') ==="
exit $rc
