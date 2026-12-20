import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.assertEquals;

public class Input {
    static int sum(int[] rows) {
        int acc = 0;
        for (int r : rows) { acc += r; }
        return acc + 1;   // bug: counts one row twice
    }
    @Test void addsUp() {
        // the same failed assertion,
        // three lines lower,
        // in another folder
        assertEquals(6, sum(new int[]{1, 2, 3}));
    }
}
