package main

import (
	"crypto/sha256"
	"fmt"
	"log"
	"net/http"
	"net/http/pprof"
	"os"
	"runtime"
	"strconv"
	"sync"
	"time"
)

var (
	mu     sync.Mutex
	cache  = make(map[int][]byte)
	order  []int
	nextID int
	fixed  = os.Getenv("FIXED") == "1"
)

func fillCache(w http.ResponseWriter, r *http.Request) {
	mu.Lock()
	defer mu.Unlock()
	nextID++
	data := make([]byte, 64*1024)
	for i := range data {
		data[i] = byte(nextID + i)
	}
	cache[nextID] = data
	order = append(order, nextID)
	// 固定版本：简单 FIFO 上限，演示释放引用；不是完整缓存实现。
	if fixed && len(order) > 32 {
		delete(cache, order[0])
		order = order[1:]
	}
	fmt.Fprintf(w, "entries=%d\n", len(cache))
}

func expensiveDigest(input []byte) [32]byte {
	result := sha256.Sum256(input)
	for i := 0; i < 20000; i++ {
		result = sha256.Sum256(result[:])
	}
	return result
}

func report(w http.ResponseWriter, r *http.Request) {
	input := []byte(r.URL.Query().Get("q"))
	if len(input) == 0 {
		input = []byte("same payload")
	}
	const rows = 80
	var result [32]byte
	if fixed {
		result = expensiveDigest(input)
	} else {
		for i := 0; i < rows; i++ {
			result = expensiveDigest(input)
		}
	}
	fmt.Fprintf(w, "rows=%d digest=%x\n", rows, result)
}

func stats(w http.ResponseWriter, r *http.Request) {
	var m runtime.MemStats
	runtime.ReadMemStats(&m)
	mu.Lock()
	entries := len(cache)
	mu.Unlock()
	fmt.Fprintf(w, "entries=%d heap_alloc=%d heap_inuse=%d sys=%d num_gc=%d goroutines=%d\n",
		entries, m.HeapAlloc, m.HeapInuse, m.Sys, m.NumGC, runtime.NumGoroutine())
}

func main() {
	business := http.NewServeMux()
	business.HandleFunc("/cache", fillCache)
	business.HandleFunc("/report", report)
	business.HandleFunc("/stats", stats)
	diagnostics := http.NewServeMux()
	diagnostics.HandleFunc("/debug/pprof/", pprof.Index)
	diagnostics.HandleFunc("/debug/pprof/profile", pprof.Profile)
	diagnostics.HandleFunc("/debug/pprof/symbol", pprof.Symbol)
	diagnostics.HandleFunc("/debug/pprof/trace", pprof.Trace)
	go func() {
		// 超时必须大于本文的 15 秒 CPU 采样窗口。
		server := &http.Server{Addr: "127.0.0.1:6060", Handler: diagnostics,
			ReadHeaderTimeout: 5 * time.Second, WriteTimeout: 60 * time.Second}
		log.Fatal(server.ListenAndServe())
	}()
	port := 8080
	if value := os.Getenv("PORT"); value != "" {
		parsed, err := strconv.Atoi(value)
		if err != nil {
			log.Fatal(err)
		}
		port = parsed
	}
	log.Printf("fixed=%v business=127.0.0.1:%d diagnostics=127.0.0.1:6060", fixed, port)
	server := &http.Server{Addr: fmt.Sprintf("127.0.0.1:%d", port), Handler: business,
		ReadHeaderTimeout: 5 * time.Second, WriteTimeout: 60 * time.Second}
	log.Fatal(server.ListenAndServe())
}
