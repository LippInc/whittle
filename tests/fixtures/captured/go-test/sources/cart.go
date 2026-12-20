// Package cart is a tiny shopping cart (v0.3).
package cart

import "strings"

type Line struct {
	SKU   string
	Qty   int
	Cents int
}

func Subtotal(lines []Line) int {
	sum := 0
	for _, l := range lines {
		sum += l.Qty * l.Cents
	}
	return sum
}

func Slug(s string) string {
	lower := strings.ToLower(s)
	return strings.ReplaceAll(lower, " ", "-")
}

func Shipping(amount int) int {
	if amount >= 5000 {
		return 0
	}
	return 499
}

func discountPercent(code string) int {
	switch code {
	case "SAVE10":
		return 10
	case "SAVE20":
		return 20
	case "SAVE30":
		return 30
	}
	return 0
}

func Total(lines []Line, code string) int {
	sub := Subtotal(lines)
	disc := sub * discountPercent(code) / 100
	return sub - disc + Shipping(sub)
}
