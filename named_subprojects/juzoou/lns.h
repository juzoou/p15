#ifndef LNS_H
#define LNS_H

#include <array>
#include <cstdint>
#include <vector>

struct LnsMove {
    uint16_t tile;
    char dir;
};

struct LnsResult {
    std::vector<LnsMove> moves;
    long long F = 0;
    long long cost = 0;
    int placed = 0;
    bool unsolvable = false;
};

LnsResult solve_lns(uint32_t rows, uint32_t cols, const std::array<uint32_t, 4>& weights,
                    const std::vector<uint16_t>& cells, double time_limit, int verbose = 0,
                    bool full = false);

#endif  // LNS_H