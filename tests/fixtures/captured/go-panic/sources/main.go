package main

import (
	"bufio"
	"fmt"
	"os"
	"strconv"
	"strings"
)

type node struct {
	val  int
	next *node
}

func main() {
	f, err := os.Open(os.Args[1])
	if err != nil {
		fmt.Println(err)
		os.Exit(3)
	}
	defer f.Close()
	var nodes []*node
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		w := strings.Fields(sc.Text())
		if len(w) == 0 {
			continue
		}
		switch w[0] {
		case "n":
			n, _ := strconv.Atoi(w[1])
			nodes = make([]*node, n)
		case "node":
			i, _ := strconv.Atoi(w[1])
			v, _ := strconv.Atoi(w[2])
			nodes[i] = &node{val: v}
		case "edge":
			a, _ := strconv.Atoi(w[1])
			b, _ := strconv.Atoi(w[2])
			nodes[a].next = nodes[b]
		}
	}
	total := 0
	for _, nd := range nodes {
		if nd != nil {
			total += nd.val
		}
	}
	fmt.Println("total", total)
}
