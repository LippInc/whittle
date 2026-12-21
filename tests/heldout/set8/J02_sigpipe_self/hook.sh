#!/bin/bash
# hook: act on the directive in the config
action=""
while IFS= read -r line; do
  case "$line" in
    action:*) action="${line#action:}"; action="${action# }"; break ;;
  esac
done < "$1"
case "$action" in
  pipe)
    echo "hook: raising SIGPIPE" >&2
    kill -13 $$
    ;;
  term)
    echo "hook: raising SIGTERM" >&2
    kill -15 $$
    ;;
  *)
    echo "hook: no action taken"
    ;;
esac
