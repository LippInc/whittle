import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.logging.Level;
import java.util.logging.Logger;

public class Main {
    record Entry(String kind, String name, double amount, double rate) {}

    static final Logger LOG = Logger.getLogger("rates");

    static void loadPlugin(String name, double rate) {
        if (rate <= 0 || rate > 1) {
            throw new IllegalArgumentException("bad rate in plugin " + name);
        }
    }

    static void validateRow(String name, double amount) {
        if (amount < 0) {
            throw new IllegalArgumentException("bad amount in row " + name);
        }
    }

    public static void main(String[] args) throws Exception {
        List<String> lines = Files.readAllLines(Path.of(args[0]));
        List<Entry> rows = new ArrayList<>();
        for (String line : lines) {
            if (line.isBlank()) continue;
            String[] p = line.trim().split("\\s+");
            String kind = p[0], name = p[1];
            double amount = Double.parseDouble(p[2]);
            double rate = Double.parseDouble(p[3]);
            if (kind.equals("plugin")) {
                try {
                    loadPlugin(name, rate);
                    System.out.println("plugin " + name + " loaded");
                } catch (IllegalArgumentException e) {
                    LOG.log(Level.SEVERE, "optional plugin " + name + " not loaded", e);
                }
            } else {
                rows.add(new Entry(kind, name, amount, rate));
            }
        }
        for (Entry e : rows) {
            validateRow(e.name(), e.amount());
            System.out.printf("row %s ok: %.2f%n", e.name(), e.amount() * e.rate());
        }
    }
}
