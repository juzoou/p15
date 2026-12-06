// Соревновательный режим: каждый кандидат проверяется на исходном поле.
// Частичный маршрут можно использовать как начало следующей попытки.
#include "solvers.hpp"

namespace p15 {
namespace {

// Удаляем уже собранные верхние строки и левые столбцы. Пустая клетка
// и все несовпадения остаются внутри. Ходы пустой не требуют перенумерации.
Problem activeCorner(const Problem& pr, const Board& b) {
    int r0 = pr.R - 2, c0 = pr.C - 2;
    for (int i = 0; i < b.N; ++i) {
        if (b.a[i] != (i + 1) % b.N) {
            r0 = std::min(r0, i / pr.C);
            c0 = std::min(c0, i % pr.C);
        }
    }
    Problem sub;
    if (!makeSubProblem(pr, b, r0, c0, sub)) throw std::logic_error("inconsistent active rectangle");
    return sub;
}

class CompleteRoutes {
public:
    CompleteRoutes(const Problem& problem, const Options& options, const Timer& clock)
        : pr(problem), opt(options), tm(clock) {}

    void consider(const Moves& moves) {
        Score score;
        if (!simulate(pr, moves, score) || score.P != pr.tiles()) return;
        Moves path = polish(pr, moves);
        if (!simulate(pr, path, score) || score.P != pr.tiles()) return;
        if (bestCost < 0 || score.cost < bestCost) {
            logf(1, opt, "[goal] complete route: cost %lld, moves %zu\n", score.cost, path.size());
            bestCost = score.cost;
            best = std::move(path);
        }
    }

    // Легальные промежуточные ходы продолжаем послойной сборкой.
    void finish(const Moves& prefix, double seconds) {
        if (tm.expired() || seconds <= 0) return;
        Options o = opt;
        o.params["runs"] = "2";
        o.params["ida-endgame"] = "0";
        o.params.erase("stop-below");   // рекорд полного поля не является рекордом подзадачи
        finishWith(prefix, o, Timer(seconds));
    }

    // То же с заданными параметрами reduce и таймером (Timer(0) -- без ограничения).
    void finishWith(const Moves& prefix, const Options& o, const Timer& t) {
        Board b;
        Score score;
        if (!simulate(pr, prefix, score, &b)) return;
        if (score.P == pr.tiles()) { consider(prefix); return; }
        if (bestCost >= 0 && score.cost >= bestCost) return;
        Problem sub = activeCorner(pr, b);
        Moves path = prefix;
        Moves tail = solveReduce(sub, o, t);
        path.insert(path.end(), tail.begin(), tail.end());
        consider(path);
    }

    Moves best;
    long long bestCost = -1;

private:
    const Problem& pr;
    const Options& opt;
    const Timer& tm;
};

// Первый ход маршрута mv, после которого несобранная часть поля (правый нижний
// прямоугольник, как в activeCorner) занимает не больше maxCells клеток.
// Возвращает false, если такого места нет (тогда k не меняется).
bool tailStart(const Problem& pr, const Moves& mv, int maxCells, size_t& k) {
    Board b(pr);
    const int R = pr.R, C = pr.C, N = R * C;
    std::vector<int> badRow(R, 0), badCol(C, 0);
    auto bad = [&](int i) { return b.a[i] != (i + 1) % N; };
    for (int i = 0; i < N; i++)
        if (bad(i)) { badRow[i / C]++; badCol[i % C]++; }
    int r0 = 0, c0 = 0;
    auto area = [&]() {
        while (r0 < R && badRow[r0] == 0) r0++;
        while (c0 < C && badCol[c0] == 0) c0++;
        return (long long)(R - std::min(r0, R - 2)) * (C - std::min(c0, C - 2));
    };
    auto change = [&](int i, int d) {
        badRow[i / C] += d;
        badCol[i % C] += d;
        if (d > 0) { r0 = std::min(r0, i / C); c0 = std::min(c0, i % C); }
    };
    if (area() <= maxCells) { k = 0; return true; }
    for (size_t i = 0; i < mv.size(); i++) {
        int from = b.nb(b.blank, mv[i]), to = b.blank;
        if (from < 0) return false;
        if (bad(from)) change(from, -1);
        if (bad(to)) change(to, -1);
        b.move(mv[i]);
        if (bad(from)) change(from, +1);
        if (bad(to)) change(to, +1);
        if (area() <= maxCells) { k = i + 1; return true; }
    }
    return false;
}

}  // namespace

namespace {

// Улучшение конца маршрута лучевым поиском: берём лучший полный маршрут,
// находим момент, когда несобранная часть поля сократилась до maxCells клеток,
// и заново собираем этот прямоугольник алгоритмом beam. Новый конец
// принимается, только если весь маршрут стал дешевле (routes.consider).
bool improveTail(const Problem& pr, const Options& opt, CompleteRoutes& routes, int maxCells, double seconds) {
    if (routes.bestCost < 0 || seconds <= 0) return false;
    const Moves base = routes.best;
    size_t k = 0;
    if (!tailStart(pr, base, maxCells, k)) return false;
    Moves path(base.begin(), base.begin() + (long)k);
    Board b;
    Score head;
    if (!simulate(pr, path, head, &b) || head.P == pr.tiles()) return false;
    Problem sub = activeCorner(pr, b);
    const long long oldTail = routes.bestCost - head.cost;
    Options o = opt;
    o.params.erase("width");
    o.params.erase("staged");
    o.params["stop-below"] = std::to_string(TILE_VALUE * sub.tiles() - oldTail);
    Timer clock(0);
    Moves tail = solveBeam(sub, o, Timer(seconds));
    const long long before = routes.bestCost;
    if (!tail.empty()) {
        path.insert(path.end(), tail.begin(), tail.end());
        routes.consider(path);
    }
    logf(1, opt, "[goal] tail %dx%d (%d cells): cost %lld -> %lld (%.2fs)\n", sub.R, sub.C, sub.cells(), before,
         routes.bestCost, clock.elapsed());
    return routes.bestCost < before;
}

}  // namespace

Moves solveForGoal(const Problem& pr, const Options& opt, const Timer& tm, const std::string& algorithm) {
    const int exactLimit = (int)std::clamp(opt.getI("exact-max-cells", 10), 0LL, 12LL);
    if ((algorithm == "exact" || algorithm == "best") && pr.cells() <= exactLimit) return solveExact(pr, opt, tm);

    Problem sub = activeCorner(pr, Board(pr));
    // Большая несобранная область (100x100 и т. п.): одна послойная сборка с
    // прежней эвристикой проводки занимает больше половины бюджета, а лучевые
    // этапы на таких полях не успевают сойтись. Поэтому сначала строится
    // гарантированный полный маршрут быстрым вариантом сборки, а оставшееся
    // время тратится на варианты, которые заведомо успевают завершиться.
    const bool large = sub.cells() > opt.getI("large-cells", 2500);
    if (algorithm == "reduce" && !large) return solveReduce(pr, opt, tm);

    CompleteRoutes routes(pr, opt, tm);
    if (large) {
        Timer clock(0);
        Options fast = opt;
        fast.params["runs"] = "1";
        fast.params["ida-endgame"] = "0";
        fast.params.erase("stop-below");
        fast.params["route-h"] = opt.has("route-h") ? opt.params.at("route-h") : "1";
        // без ограничения времени: без полного маршрута ответа нет вообще
        routes.finishWith({}, fast, Timer(0));
        const double tFast = clock.elapsed();
        logf(1, opt, "[goal] fast construction: cost %lld (%.2fs)\n", routes.bestCost, tFast);

        const bool tailAlgo = (algorithm == "beam" || algorithm == "best") && !pr.allCostsZero();
        // запас на финальную проверку и запись решения (миллионы ходов)
        const double outReserve = 0.3 + 0.25 * (double)routes.best.size() / 1e6;
        // Классическая эвристика проводки даёт другой полный маршрут (обычно
        // на доли процента дешевле), но строится в 2-3 раза дольше. Лучевое
        // улучшение конца маршрута окупает время лучше, поэтому классический
        // вариант запускается только при большом запасе времени.
        if (opt.getI("classic", 1) != 0 && !opt.has("route-h") && routes.bestCost >= 0) {
            double budget = tm.remaining() - outReserve;
            double need = tFast * opt.getD("classic-ratio", 3.0) + (tailAlgo ? opt.getD("classic-after", 30.0) : 0.0);
            if (budget > need) {
                Options classic = opt;
                classic.params["runs"] = "1";
                classic.params["ida-endgame"] = "0";
                classic.params["route-h"] = "0";
                classic.params["stop-below"] = std::to_string(TILE_VALUE * sub.tiles() - routes.bestCost);
                const long long before = routes.bestCost;
                Timer c2(0);
                routes.finishWith({}, classic, Timer(budget - (tailAlgo ? opt.getD("classic-after", 30.0) : 0.0)));
                logf(1, opt, "[goal] classic construction: cost %lld -> %lld (%.2fs)\n", before, routes.bestCost,
                     c2.elapsed());
            }
        }
        if (tailAlgo) {
            // Конец маршрута -- лучом. Размер области подбирается под остаток
            // времени: скорость лучевого поиска на клетку примерно в 30 раз
            // ниже скорости быстрой сборки (замер на этом же поле и машине).
            const double perCell = std::max(1e-6, tFast / sub.cells()) * opt.getD("tail-factor", 30.0);
            double budget = tm.remaining() - outReserve;
            int cells = opt.has("tail-cells") ? (int)opt.getI("tail-cells", 400)
                                              : (int)std::clamp(budget / perCell, 400.0, (double)sub.cells());
            while (budget > 1.0) {
                improveTail(pr, opt, routes, cells, budget);
                if (cells >= sub.cells()) break;
                cells = std::min(sub.cells(), cells * 3 / 2);
                budget = tm.remaining() - outReserve;
            }
        }
        logf(1, opt, "[goal] large schedule done (%.2fs)\n", tm.elapsed());
        return routes.best;
    }

    // Сначала сохраняем полное решение. Для exact на больших полях это
    // основной алгоритм: конструктивное уменьшение + Дейкстра на остатке.
    routes.finish({}, algorithm == "exact" ? tm.remaining() : tm.remaining() * 0.3);
    if (algorithm == "exact" || tm.expired() || pr.allCostsZero()) return routes.best;

    if (algorithm == "ida" || (algorithm == "best" && sub.cells() <= 16)) {
        // IDA* получает уже известное полное решение как верхнюю границу стоимости.
        // Начальная послойная сборка тоже выполнялась внутри этого прямоугольника.
        if (sub.cells() > 36) {
            Options endgame = opt;
            endgame.params["runs"] = "2";
            endgame.params["ida-endgame"] = "1";
            routes.consider(solveReduce(sub, endgame, Timer(tm.remaining())));
            return routes.best;
        }
        IdaResult result = idaSearch(sub, routes.best, tm.remaining(), opt);
        routes.consider(result.moves);
        return routes.best;
    }
    if (algorithm == "greedy") {
        Moves prefix = solveGreedy(sub, opt, Timer(tm.remaining() * 0.35));
        routes.finish(prefix, tm.remaining());
        return routes.best;
    }

    // beam и портфель best. На больших полях глобальный луч восстанавливает
    // длинные цепочки локальных сдвигов. Послойный алгоритм завершает остаток.
    if (sub.cells() > 36 && !opt.has("width") && !opt.has("staged")) {
        Moves prefix;
        for (int pass = 0; pass < 4 && !tm.expired(); ++pass) {
            Board b;
            Score before;
            if (!simulate(pr, prefix, before, &b) || before.P == pr.tiles()) break;
            Problem active = activeCorner(pr, b);
            double budget = std::min(1.5, tm.remaining() * 0.10);
            if (budget <= 0) break;
            Moves next = improveBeamPrefix(active, opt, Timer(budget), pass == 0 ? 64 : 96);
            if (next.empty()) break;
            prefix.insert(prefix.end(), next.begin(), next.end());
            routes.finish(prefix, tm.remaining() * 0.2);
        }
        if (!prefix.empty() && !tm.expired()) {
            Board b;
            Score score;
            if (simulate(pr, prefix, score, &b) && score.P != pr.tiles()) {
                Problem rest = activeCorner(pr, b);
                Options o = opt;
                if (routes.bestCost >= 0) o.params["stop-below"] = std::to_string(TILE_VALUE * rest.tiles() - routes.bestCost + score.cost);
                Moves tail = solveBeam(rest, o, Timer(tm.remaining() * 0.40));
                prefix.insert(prefix.end(), tail.begin(), tail.end());
                routes.consider(prefix);
            }
        }
    }
    if (!tm.expired()) {
        Options o = opt;
        if (routes.bestCost >= 0) o.params["stop-below"] = std::to_string(TILE_VALUE * sub.tiles() - routes.bestCost);
        routes.consider(solveBeam(sub, o, Timer(tm.remaining())));
    }
    // Луч останавливается, если следующая ширина не успевает, и часть бюджета
    // остаётся. Её тратим на конец лучшего маршрута: на меньшей области луч
    // успевает стать шире. Новый конец принимается только если он дешевле.
    if (sub.cells() > 36 && !opt.has("width") && !opt.has("staged") && opt.getI("tail", 1) != 0 &&
        !pr.allCostsZero()) {
        int cells = std::max(36, sub.cells() / 4);
        while (tm.remaining() > 0.5 && routes.bestCost >= 0) {
            improveTail(pr, opt, routes, cells, tm.remaining() - 0.2);
            if (cells >= sub.cells()) break;
            cells = std::min(sub.cells(), cells * 2);
        }
    }
    return routes.best;
}

}  // namespace p15
