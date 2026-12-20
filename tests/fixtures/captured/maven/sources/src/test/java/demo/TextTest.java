package demo;

import static org.junit.jupiter.api.Assertions.*;
import org.junit.jupiter.api.Test;

class TextTest {
    @Test
    void capitalizes() {
        assertEquals("Hello", Text.capitalize("hello"));
    }

    @Test
    void reversesWords() {
        assertEquals("c b a", Text.reverseWords("a b c"));
    }

    @Test
    void countsVowels() {
        assertEquals(5, Text.vowels("education"));
    }
}
