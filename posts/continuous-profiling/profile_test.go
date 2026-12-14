package main

import (
	"bytes"
	"net/http/httptest"
	"runtime"
	"testing"
)

// Run each cache policy in a fresh test process. No network listener is needed.
func TestCache(t *testing.T) {
	cache = make(map[int][]byte)
	order = nil
	nextID = 0
	req := httptest.NewRequest("GET", "/cache", nil)
	for round := 0; round <= 3; round++ {
		if round > 0 {
			for i := 0; i < 500; i++ {
				fillCache(httptest.NewRecorder(), req)
			}
		}
		runtime.GC()
		var m runtime.MemStats
		runtime.ReadMemStats(&m)
		want := round * 500
		if fixed && want > 32 {
			want = 32
		}
		if len(cache) != want {
			t.Fatalf("round %d: got %d entries, want %d", round, len(cache), want)
		}
		t.Logf("requests=%d entries=%d HeapAlloc=%d (%.2f MiB)", round*500, len(cache), m.HeapAlloc, float64(m.HeapAlloc)/(1<<20))
	}
}

func TestReport(t *testing.T) {
	original := fixed
	t.Cleanup(func() { fixed = original })
	for _, query := range []string{"", "hello", "E1042"} {
		req := httptest.NewRequest("GET", "/report?q="+query, nil)
		before, after := httptest.NewRecorder(), httptest.NewRecorder()
		fixed = false
		report(before, req)
		fixed = true
		report(after, req)
		if before.Code != 200 || after.Code != 200 || !bytes.Equal(before.Body.Bytes(), after.Body.Bytes()) {
			t.Errorf("q=%q: responses differ or failed", query)
		}
	}
}

func BenchmarkReport(b *testing.B) {
	req := httptest.NewRequest("GET", "/report?q=hello", nil)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		report(httptest.NewRecorder(), req)
	}
}
