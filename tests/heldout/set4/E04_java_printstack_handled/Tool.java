import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;

public class Tool {
    public static void main(String[] args) throws Exception {
        for (String raw : Files.readAllLines(Path.of(args[0]))) {
            String line = raw.trim();
            if (line.isEmpty() || line.startsWith("#")) {
                continue;
            }
            if (line.equals("cache=missing")) {
                try {
                    Files.readString(Path.of("cache.dat"));
                } catch (java.io.IOException e) {
                    System.out.println("cache unreadable, going on without it");
                    e.printStackTrace();
                }
            }
            if (line.startsWith("currency=")) {
                String code = line.substring("currency=".length());
                if (!code.equals("USD") && !code.equals("EUR")) {
                    throw new IllegalArgumentException("unknown currency: " + code);
                }
            }
        }
        System.out.println("batch done");
    }
}
