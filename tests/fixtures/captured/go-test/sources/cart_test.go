package cart

import (
	"testing"
	"time"
)

func TestSubtotal(t *testing.T) {
	lines := []Line{{"A", 2, 1999}, {"B", 1, 4500}}
	if got := Subtotal(lines); got != 8498 {
		t.Fatalf("Subtotal = %d, want 8498", got)
	}
}

func TestSlug(t *testing.T) {
	if got := Slug("Hello World"); got != "hello-world" {
		t.Errorf("Slug = %q", got)
	}
}

func TestTotalWithCoupon(t *testing.T) {
	start := time.Now()
	lines := []Line{{"A", 2, 1999}, {"B", 1, 4500}}
	got := Total(lines, "SAVE10")
	t.Logf("computed in %v", time.Since(start))
	if got != 7648 {
		t.Fatalf("Total = %d, want 7648 (cart of %d lines)", got, len(lines))
	}
}

func TestShippingFree(t *testing.T) {
	if Shipping(9000) != 0 {
		t.Fatal("expected free shipping")
	}
}
