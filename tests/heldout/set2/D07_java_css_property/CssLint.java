import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public class CssLint {
    private static final Set<String> LENGTH_PROPS = new HashSet<>(Arrays.asList(
        "width", "height", "min-width", "max-width",
        "min-height", "max-height", "border-width",
        "padding", "margin", "top", "left", "gap"
    ));

    private static final Set<String> OTHER_PROPS = new HashSet<>(Arrays.asList(
        "color", "background", "display", "position",
        "font-weight", "opacity", "z-index", "border-style"
    ));

    private static final Pattern NUMBER_ONLY = Pattern.compile("^-?[0-9]+(\\.[0-9]+)?$");
    private static final Pattern WITH_UNIT = Pattern.compile("^-?[0-9]+(\\.[0-9]+)?(px|em|rem|%|vh|vw)$");

    public static void main(String[] args) throws Exception {
        if (args.length < 1) {
            System.err.println("usage: java CssLint <file.css>");
            System.exit(2);
        }
        String src = Files.readString(Path.of(args[0]));
        src = src.replaceAll("/\\*[\\s\\S]*?\\*/", "");
        int idx = 0;
        while (idx < src.length()) {
            while (idx < src.length() && Character.isWhitespace(src.charAt(idx))) {
                idx++;
            }
            if (idx >= src.length()) {
                break;
            }
            int open = src.indexOf('{', idx);
            if (open < 0) {
                throw new IllegalStateException("missing opening '{' in stylesheet");
            }
            String selector = src.substring(idx, open).trim();
            if (selector.isEmpty()) {
                throw new IllegalStateException("empty CSS selector before '{'");
            }
            int close = src.indexOf('}', open + 1);
            if (close < 0) {
                throw new IllegalStateException("unclosed '{' for selector " + selector);
            }
            String body = src.substring(open + 1, close);
            checkDeclarations(body);
            idx = close + 1;
        }
    }

    private static void checkDeclarations(String body) {
        String[] parts = body.split(";");
        for (String raw : parts) {
            String decl = raw.trim();
            if (decl.isEmpty()) {
                continue;
            }
            int colon = decl.indexOf(':');
            if (colon <= 0) {
                throw new IllegalStateException("malformed CSS declaration: " + decl);
            }
            String prop = decl.substring(0, colon).trim();
            String val = decl.substring(colon + 1).trim();
            if (val.isEmpty()) {
                throw new IllegalStateException("empty value for property '" + prop + "'");
            }
            if (!LENGTH_PROPS.contains(prop) && !OTHER_PROPS.contains(prop)) {
                throw new IllegalArgumentException("unknown CSS property '" + prop + "'");
            }
            if (LENGTH_PROPS.contains(prop)) {
                if ( val.equals("0") || WITH_UNIT.matcher(val).matches() ) {
                    continue;
                }
                Matcher m = NUMBER_ONLY.matcher(val);
                if (m.matches()) {
                    throw new IllegalArgumentException(
                        "missing unit on length property '" + prop + "' (value: " + val + ")"
                    );
                }
                throw new IllegalArgumentException(
                    "invalid length '" + val + "' on property '" + prop + "'"
                );
            }
        }
    }
}
