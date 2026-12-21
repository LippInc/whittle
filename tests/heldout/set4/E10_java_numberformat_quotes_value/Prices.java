public class Prices {
    public static void main(String[] args) throws Exception {
        long total = 0;
        for (String raw : java.nio.file.Files.readAllLines(java.nio.file.Path.of(args[0]))) {
            String line = raw.trim();
            if (line.isEmpty() || line.startsWith("#")) {
                continue;
            }
            String[] parts = line.split("\\s+");
            if (parts[0].equals("price")) {
                total += Long.parseLong(parts[1]);
            }
        }
        System.out.println("total " + total);
    }
}
