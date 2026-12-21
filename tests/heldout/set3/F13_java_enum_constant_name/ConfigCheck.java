import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;

public class ConfigCheck {
    enum Mode { FAST, SLOW, TURBO, TURBOCHARGED }

    public static void main(String[] args) throws Exception {
        List<String> lines = Files.readAllLines(Path.of(args[0]));
        String mode = null, backup = null;
        for (String line : lines) {
            if (line.isBlank() || line.startsWith("#")) continue;
            String[] kv = line.split("=", 2);
            if (kv[0].equals("mode")) mode = kv[1];
            else if (kv[0].equals("backup")) backup = kv[1];
            else System.out.println("ignored key " + kv[0]);
        }
        Mode m = Mode.valueOf(mode);
        System.out.println("mode ok: " + m);
        Mode b = Mode.valueOf(backup);
        System.out.println("backup ok: " + b);
    }
}
