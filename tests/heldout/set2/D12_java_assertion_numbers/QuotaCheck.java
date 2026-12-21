import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;

public class QuotaCheck {
    public static void main(String[] args) throws Exception {
        if (args.length < 1) {
            System.err.println("usage: java QuotaCheck <seats.log>");
            System.exit(2);
        }
        List<String> lines = Files.readAllLines(Path.of(args[0]));
        int activeSeats = 0;
        int lineNo = 0;
        for (String raw : lines) {
            lineNo++;
            String line = raw.trim();
            if (line.isEmpty() || line.startsWith("#")) {
                continue;
            }
            String[] parts = line.split("\\s+");
            String kind = parts[0];
            if (kind.equals("COMMENT") || kind.equals("AUDIT")) {
                continue;
            }
            if (kind.equals("GRANT")) {
                if (parts.length != 3) {
                    throw new IllegalArgumentException("malformed GRANT at line " + lineNo);
                }
                int seats = Integer.parseInt(parts[2]);
                if (seats < 0) {
                    throw new IllegalArgumentException("negative seat count at line " + lineNo);
                }
                activeSeats += seats;
                continue;
            }
            throw new IllegalArgumentException("unknown record type '" + kind + "'");
        }
        if (activeSeats != 5) {
            throw new AssertionError("expected 5 active seats, got " + activeSeats);
        }
    }
}
