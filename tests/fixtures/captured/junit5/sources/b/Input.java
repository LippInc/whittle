import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.assertEquals;

public class Input {
    static int sum(int[] rows) {
        int acc = 0;
        for (int r : rows) { acc += r; }
        return acc + 1;   // bug: counts one row twice
    }
    @Test void splitsEvenly() {
        assertEquals(0, sum(new int[]{2, 2}) % 2);   // another assertion: the odd total
    }
}
