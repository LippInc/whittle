import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.regex.Pattern;

public class LabelCheck {
    private static final Pattern PREFIX_RE = Pattern.compile("^[a-z0-9]+(\\.[a-z0-9]+)*$");
    private static final Pattern NAME_RE = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9_.-]*$");
    private static final Pattern VALUE_RE = Pattern.compile("^[a-z0-9]([a-z0-9_.-]*[a-z0-9])?$");

    public static void main(String[] args) throws Exception {
        if (args.length < 1) {
            System.err.println("usage: java LabelCheck <pod.labels>");
            System.exit(2);
        }
        List<String> lines = Files.readAllLines(Path.of(args[0]));
        int lineNo = 0;
        for (String raw : lines) {
            lineNo++;
            String line = raw.trim();
            if (line.isEmpty() || line.startsWith("#")) {
                continue;
            }
            int colon = line.indexOf(':');
            if (colon <= 0) {
                throw new IllegalStateException("missing ':' at line " + lineNo);
            }
            String key = line.substring(0, colon).trim();
            String val = line.substring(colon + 1).trim();
            int slash = key.indexOf('/');
            if (slash <= 0 || slash != key.lastIndexOf('/')) {
                throw new IllegalStateException("label key must have 'prefix/name' form: " + key);
            }
            String prefix = key.substring(0, slash);
            String name = key.substring(slash + 1);
            if (!PREFIX_RE.matcher(prefix).matches() || !NAME_RE.matcher(name).matches()) {
                throw new IllegalStateException("malformed label key '" + key + "'");
            }
            if (!VALUE_RE.matcher(val).matches()) {
                throw new IllegalArgumentException(
                    "uppercase or invalid characters in label '" + key + "'"
                );
            }
        }
    }
}
