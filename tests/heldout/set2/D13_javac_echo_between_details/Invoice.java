public class Invoice {
    private final int unitPrice;
    private final int quantity;

    public Invoice(int unitPrice, int quantity) {
        this.unitPrice = unitPrice;
        this.quantity = quantity;
    }

    public int lineSubtotal() {
        return this.unitPrice * this.quantity;
    }

    public static int clampFee(int fee, int minFee, int maxFee) {
        if (fee < minFee) {
            return minFee;
        }
        if (fee > maxFee) {
            return maxFee;
        }
        return fee;
    }

    public int computeFinalTotal(boolean express) {
        int subtotal = lineSubtotal();
        int shippingFee = clampFee(express ? 35 : 15, 10, 100);
        int handlingFee = 8;
        int taxAmount = (subtotal * 7) / 100;
        int finalAmount = subtotal + discountRate + shippingFee + handlingFee + taxAmount + 50;
        return finalAmount;
    }

    public String describe() {
        return "Invoice(" + unitPrice + " x " + quantity + ")";
    }
}
