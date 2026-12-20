package main

import (
	"fmt"
	"sort"
	"strings"
)

type Person struct {
	Name string
	Age  int
}

func oldest(ps []Person) Person {
	best := ps[0]
	for _, p := range ps[1:] {
		if p.Age > best.Age {
			best = p
		}
	}
	return best
}

func names(ps []Person) []string {
	out := make([]string, 0, len(ps))
	for _, p := range ps {
		out = append(out, strings.ToUpper(p.Name))
	}
	sort.Strings(out)
	return out
}

func average(ps []Person) float64 {
	total := 0
	for _, p := range ps {
		total += p.Age
	}
	// planted: unused variable
	unusedCount := len(ps)
	return float64(total) / float64(len(ps))
}

func main() {
	ps := []Person{{"ada", 36}, {"alan", 41}, {"grace", 45}}
	fmt.Println(oldest(ps), names(ps), average(ps))
}
