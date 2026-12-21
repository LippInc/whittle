# validate settings.ini: every key must be known and values must be well-formed
BEGIN { FS = "="; errors = 0 }
/^[[:space:]]*#/ || /^[[:space:]]*$/ { next }
{
    key = $1
    val = $2
    gsub(/^[ \t]+|[ \t]+$/, "", key)
    gsub(/^[ \t]+|[ \t]+$/, "", val)
    if (key == "host") {
        if (val !~ /^[a-z0-9.-]+$/) { print "ERROR: invalid host value: " val > "/dev/stderr"; errors++ }
    } else if (key == "port") {
        if (val !~ /^[0-9]+$/ || val + 0 < 1 || val + 0 > 65535) { print "ERROR: port out of range: " val > "/dev/stderr"; errors++ }
    } else if (key == "retries") {
        if (val !~ /^[0-9]+$/ || val + 0 > 10) { print "ERROR: bad retry count: " val > "/dev/stderr"; errors++ }
    } else if (key == "region") {
        if (val == "") { print "ERROR: empty region" > "/dev/stderr"; errors++ }
    } else {
        print "ERROR: unknown key: " key > "/dev/stderr"; errors++
    }
}
END {
    if (errors > 0) { print "validation failed in " FILENAME ": " errors > "/dev/stderr"; exit 2 }
    print "settings ok"
}
