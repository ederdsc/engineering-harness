package example;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.assertEquals;

public class CalculationsTest {
    @Test
    void addsInputs() {
        assertEquals(5, Calculations.total(2, 3));
    }
}
