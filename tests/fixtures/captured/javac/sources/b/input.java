public class input {
    static int[] cells = {1, 2, 3};
    public static void main(String[] args) {
        int sum = 0;
        for (int cell : cells) { sum += cell; }
        int label = "many";   // bug: String does not fit int
        System.out.println("total is " + sum + label);
    }
}
