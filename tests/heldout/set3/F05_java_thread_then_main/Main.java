import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;

public class Main {
    static class ShardWorker extends Thread {
        final String name;
        final int count;
        ShardWorker(String name, int count) { super("shard-" + name); this.name = name; this.count = count; }
        @Override public void run() {
            if (count > 1000) {
                throw new IllegalStateException("shard overflow: " + name);
            }
            System.out.println("shard " + name + " ok: " + count);
        }
    }

    static void check(String name, int value) {
        if (value < 0) {
            throw new IllegalArgumentException("negative check for " + name);
        }
        System.out.println("check " + name + " ok: " + value);
    }

    public static void main(String[] args) throws Exception {
        List<String> lines = Files.readAllLines(Path.of(args[0]));
        List<ShardWorker> workers = new ArrayList<>();
        List<String[]> checks = new ArrayList<>();
        for (String line : lines) {
            if (line.isBlank()) continue;
            String[] p = line.trim().split("\\s+");
            if (p[0].equals("shard")) workers.add(new ShardWorker(p[1], Integer.parseInt(p[2])));
            else if (p[0].equals("check")) checks.add(p);
        }
        for (ShardWorker w : workers) { w.start(); w.join(); }
        for (String[] c : checks) check(c[1], Integer.parseInt(c[2]));
        System.out.println("all done");
    }
}
