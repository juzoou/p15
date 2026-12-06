// route.hpp -- проводка одной фишки / пустой клетки по полю с запретными клетками.
#pragma once
#include "common.hpp"

namespace p15 {

class Router {
public:
    explicit Router(const Problem& pr);

    std::vector<uint8_t> locked;   // 1 = клетку трогать нельзя (фишка уже на месте)

    // Перевести пустую клетку в goal, не задевая locked и avoid (-1 = нет).
    // Ходы дописываются в out и применяются к b. false -- пути нет.
    bool moveBlank(Board& b, int goal, int avoid, Moves& out);
    // То же, но в ближайшую (по стоимости) из нескольких клеток.
    bool moveBlankAny(Board& b, const std::vector<int>& goals, int avoid, Moves& out);
    // Перевести фишку t в клетку goal оптимальным (по стоимости) способом
    // в модели "фишка + пустая клетка". Ходы дописываются в out и применяются к b.
    bool moveTile(Board& b, int t, int goal, Moves& out);
    // Только стоимость такой проводки (поле не меняется); -1 -- невозможно
    // или дороже limit (limit < 0 -- без ограничения).
    long long tileCost(const Board& b, int t, int goal, long long limit = -1);

    long long lastCost = 0;        // стоимость последней успешной проводки

    // Эвристика A* проводки фишки. false (по умолчанию) -- прежняя
    // (взвешенное манхэттенское + 2*cmin на шаг). true -- точная стоимость
    // проводки на поле без препятствий: тот же оптимум стоимости, поиск в
    // 1.5-2 раза быстрее, но среди равных по стоимости путей может быть выбран
    // другой (итог всей сборки отличается в пределах долей процента в обе стороны).
    void setFreeHeuristic(bool on);
    bool freeHeuristic() const { return useFreeH; }

private:
    const Problem& pr;
    int R, C, N;
    long long cmin;

    int nbr(int cell, int d) const {
        int r = cell / C + DROW[d], c = cell % C + DCOL[d];
        if (r < 0 || r >= R || c < 0 || c >= C) return -1;
        return r * C + c;
    }
    long long hTile(int p, int goal) const;
    // Эвристика A*: точная стоимость проводки на поле без запретных клеток
    // (смещение фишки от цели + сторона пустой). Запретные клетки и края поля
    // только удорожают проводку, поэтому оценка допустима и согласована.
    std::vector<long long> freeH;
    bool useFreeH = false;
    int HW = 0;   // ширина таблицы смещений: 2*C-1
    void buildFreeH();
    long long hState(int st, int goal) const {
        int p = st >> 2;
        int dr = p / C - goal / C + (R - 1), dc = p % C - goal % C + (C - 1);
        return freeH[((size_t)dr * HW + dc) * 4 + (st & 3)];
    }

    // Дейкстра для пустой клетки по всему полю
    std::vector<long long> gd;
    std::vector<int> gpar, gtouched;
    int blankDijkstra(int src, const int* targets, int nt, int avoid, long long* outCost);
    void extractBlankPath(int src, int dst, Moves& path) const;

    // обход вокруг фишки: из клетки со стороны s1 в клетку со стороны s2.
    // Стоимость зависит только от locked (в окне 7x7 вокруг фишки, а при
    // обходе через всё поле -- от всего locked), поэтому кэш живёт между
    // поисками: при изменении locked сбрасываются только затронутые записи.
    std::vector<uint8_t> aroundOk;      // 1 -- значение в кэше актуально
    std::vector<long long> aroundVal;
    std::vector<uint8_t> lockedSnap;    // locked на момент последней синхронизации кэша
    std::vector<int> aroundGlobal;      // ключи, посчитанные обходом по всему полю
    void syncAroundCache();
    long long aroundCost(int p, int s1, int s2, Moves* path);

    // A* по состояниям (клетка фишки, сторона пустой клетки)
    std::vector<long long> sd;
    std::vector<int> spar, stouched;
    struct HeapEntry {
        long long f, g;
        int st;
    };
    std::vector<HeapEntry> heap;
    // пути пустой к четырём сторонам фишки из последнего search (для moveTile)
    Moves startPath[4];
    bool startPathOk[4] = {false, false, false, false};
    long long search(const Board& b, int t, int goal, long long limit, std::vector<int>* chain);
};

}  // namespace p15
