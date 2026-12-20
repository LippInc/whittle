public class input {
    static int[] cells = {1, 2, 3};
    public static void main(String[] args) {
        int sum = 0;
        for (int cell : cells) { sum += cell; }
        // the same compile error,
        // three lines lower,
        // in another folder
        System.out.println("total is " + totals);   // bug: totals does not exist
    }
}
