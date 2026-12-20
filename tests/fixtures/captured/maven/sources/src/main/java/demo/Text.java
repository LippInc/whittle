package demo;

/** Text helpers. */
public final class Text {
    private Text() {}

    public static String capitalize(String s) {
        if (s.isEmpty()) {
            return s;
        }
        return Character.toUpperCase(s.charAt(0)) + s.substring(1);
    }

    public static String reverseWords(String s) {
        String[] w = s.split(" ");
        StringBuilder b = new StringBuilder();
        for (int i = w.length - 1; i >= 0; i--) {
            b.append(w[i]);
            if (i > 0) b.append(' ');
        }
        return b.toString();
    }

    public static int vowels(String s) {
        int n = 0;
        for (char c : s.toCharArray()) {
            // planted: "aeio" forgets u
            if ("aeio".indexOf(c) >= 0) n++;
        }
        return n;
    }
}
