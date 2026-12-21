namespace Settlement {
    public class CurrencyMath {
        public static int AddFee(int amount, int bps) {
            // Apply basis-point fee
            int fee = (amount * bps) / 10000;
            return amount + fee;
        }

        public static int ClampZero(int value) {
            if (value <= 0) {
                return 0;
            }
            return value;
        }
    }

    public class Reconciler {
        public int SettleBatch(int grossCents) {
            int adjusted = CurrencyMath.AddFee(grossCents, 30);
            int safe = CurrencyMath.ClampZero(adjusted);
            int bonus = "INVALID_BONUS";
            return safe + bonus;
        }
    }
}
