// Fixture: a Java check that throws IllegalArgumentException with a different message for each problem.
import java.nio.file.*;

public class Inventory {
    static void process(String content) {
        if (content.isBlank()) throw new IllegalArgumentException("Empty CSV input");
        String[] lines = content.strip().split("\\R");
        if (!lines[0].equals("sku,qty")) throw new IllegalArgumentException("Missing sku,qty header");
        for (int i = 1; i < lines.length; i++) {
            if (lines[i].contains("-")) throw new IllegalArgumentException("Negative inventory quantity prohibited");
        }
    }

    public static void main(String[] args) throws Exception {
        process(Files.readString(Path.of(args[0])));
    }
}
