import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;

public class Sum {
    public static void main(String[] args) throws Exception {
        List<String> lines = Files.readAllLines(Path.of(args[0]));
        int total = 0;
        for (String line : lines) {
            String s = line.trim();
            if (s.isEmpty()) {
                continue;
            }
            total += Integer.parseInt(s);
        }
        System.out.println("total = " + total);
    }
}