namespace Settlement {
    public class CurrencyMath {
        public static int AddFee(int amount, int bps) {
            int fee = (amount * bps) / 10000;
            return amount + fee;
        }

        public static int ClampZero(int value) {
            if (value < 0) {
                return 0;
            }
            return value;
        }
    }

    public class BatchSummary {
        public int Count;
        public int NetCents;

        public void Record(int cents) {
            Count = Count + 1;
            NetCents = NetCents + CurrencyMath.ClampZero(cents);
        }
    }

    public class Reconciler {
        public int SettleBatch(int grossCents) {
            BatchSummary summary = new BatchSummary();
            int adjusted = CurrencyMath.AddFee(grossCents, 25);
            summary.Record(adjusted);
            int mismatchCode = "ERR_OVERFLOW";
            return summary.NetCents + mismatchCode;
        }
    }
}
