import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;

public class Scan {
    public static void main(String[] args) throws Exception {
        List<String> lines = Files.readAllLines(Path.of(args[0]));
        int n = lines.size();
        for (int i = 0; i < n; i++) {
            String s = lines.get(i).trim();
            System.out.println("line " + (i + 1) + "/" + n + ": " + s);
            if (s.equals("BOMB")) {
                throw new IllegalArgumentException("bad opcode 'BOMB' at index " + i + " of " + n);
            }
        }
        System.out.println("scanned " + n + " lines, no bad opcode");
    }
}