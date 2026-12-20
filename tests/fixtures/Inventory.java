// Fixture: a Java check that throws IllegalArgumentException with a different message for each problem.
// Java 8 API only (trim, Paths.get, readAllBytes): GitHub's Windows image and many laptops still have JDK 8 first on
// the PATH, where isBlank, strip, Files.readString and Path.of do not compile.
import java.nio.charset.StandardCharsets;
import java.nio.file.*;

public class Inventory {
    static void process(String content) {
        if (content.trim().isEmpty()) throw new IllegalArgumentException("Empty CSV input");
        String[] lines = content.trim().split("\\R");
        if (!lines[0].equals("sku,qty")) throw new IllegalArgumentException("Missing sku,qty header");
        for (int i = 1; i < lines.length; i++) {
            if (lines[i].contains("-")) throw new IllegalArgumentException("Negative inventory quantity prohibited");
        }
    }

    public static void main(String[] args) throws Exception {
        process(new String(Files.readAllBytes(Paths.get(args[0])), StandardCharsets.UTF_8));
    }
}
