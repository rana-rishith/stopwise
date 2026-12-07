"""ConstraintSet - every CVRPTW rule in one place (Class Diagram 2).

Timing rule (REQ-14, REQ-15)
----------------------------
The vehicle may leave the depot at any time after it opens. A forward pass
from opening time gives the earliest schedule:

    arrival_k = departure_{k-1} + travel(k-1, k)
    start_k   = max(arrival_k, window_start_k)        wait if early
    late      if start_k > window_end_k
    departure_k = start_k + service_k

Leaving the depot later by D seconds removes waiting without moving the
return time, as long as D does not exceed the waiting it absorbs. With
W_k = waiting accumulated at stops 1..k, the largest safe delay is

    D* = max(0, min(W_n,
                    min_k (W_k + window_end_k - start_k),
                    W_n + depot_close - return))

(Savelsbergh's "forward time slack"). The route duration is then
``earliest_duration - D*``, and that is what must fit within the vehicle's
maximum shift length. Drivers therefore never sit at the depot's gate
waiting for a 14:00 window when they could have left later.

Keywords and short forms used in this file
------------------------------------------
TW                 : time window - earliest and latest time service may start at a stop
node               : a point in the matrix; 0 = depot, k = the k-th order of the request
depot              : node 0; every route starts and ends there
demand             : load (kg) delivered at a stop; summed per route and compared with capacity
capacity           : maximum load (kg) a vehicle may carry on one route
service time       : minutes/seconds spent at a stop (unloading, signature)
shift              : maximum route duration of a vehicle, from leaving to returning to the depot
forward time slack : how long departure can be delayed without making any later stop late
                     (Savelsbergh)
feasible           : satisfies every constraint: capacity, time windows, depot hours, shift, locks
lock               : dispatcher's pin of a stop to a vehicle or to a position, honoured on re-
                     optimisation (REQ-26)
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from route_optimizer.optimizer.matrix import DistanceMatrix
from route_optimizer.optimizer.request import OptimizationRequest


@dataclass
class StopTiming:
    node: int
    arrival: int
    start: int
    departure: int
    wait: int
    load_after: int
    distance_from_prev: int
    late_by: int = 0


@dataclass
class RouteSchedule:
    vehicle: int
    stops: list[StopTiming]
    depart_depot: int
    return_depot: int
    distance: int
    load: int

    @property
    def duration(self) -> int:
        """Seconds from leaving the depot to returning to it."""
        return self.return_depot - self.depart_depot


class ConstraintSet:
    def __init__(self, request: OptimizationRequest, matrix: DistanceMatrix, allow_late_arrival: bool = False):
        """Copy every constraint into flat lists indexed by node, so checks are fast."""
        self.req = request
        self.m = matrix
        self.allow_late_arrival = allow_late_arrival
        n = request.n_nodes
        self.demand = [request.demand(i) for i in range(n)]
        self.service = [request.service(i) for i in range(n)]
        self.tw = [request.window(i) for i in range(n)]
        self.capacity = [v.capacity for v in request.vehicles]
        self.max_shift = [v.max_shift_s for v in request.vehicles]
        self.open_s = request.depot.open_s
        self.close_s = request.depot.close_s
        self.lock_vehicle = [None] + [request.locked_vehicle_index(k) for k in range(1, n)]
        self.lock_position = [None] + [request.locked_position(k) for k in range(1, n)]
        self.has_locks = any(x is not None for x in self.lock_vehicle)

    # Class Diagram 2 names the capacity and shift limits; these accessors
    # expose them per vehicle because the fleet may be mixed.
    def vehicle_capacity(self, vehicle: int) -> int:
        """Capacity of vehicle index v."""
        return self.capacity[vehicle]

    def max_shift_duration(self, vehicle: int) -> int:
        """Maximum route duration of vehicle index v, in seconds."""
        return self.max_shift[vehicle]

    # ------------------------------------------------------------- fast path
    def is_feasible(self, nodes: Sequence[int], vehicle: int) -> bool:
        """O(n) check used inside every search loop."""
        if not nodes:
            return True  # an empty route (unused vehicle) is always feasible
        # 1) Locks (REQ-26): a locked order must be on its vehicle, at its position.
        if self.has_locks:
            for pos, n in enumerate(nodes, start=1):
                lv = self.lock_vehicle[n]
                if lv is not None and lv != vehicle:
                    return False
                lp = self.lock_position[n]
                if lp is not None and lp != pos:
                    return False
        # 2) Capacity (REQ-13): total demand on the route must fit the vehicle.
        demand = self.demand
        load = 0
        for n in nodes:
            load += demand[n]
        if load > self.capacity[vehicle]:
            return False
        # 3) Time windows (REQ-14): forward pass from depot opening time.
        #    Local variables make the loop faster (it runs millions of times).
        time = self.m.travel_time
        tw = self.tw
        service = self.service
        t = self.open_s  # t = current clock time along the route (seconds since midnight)
        prev = 0  # previous node; we start at the depot (node 0)
        waited = 0  # W_k: total waiting so far (arrived before a window opened)
        slack = 1 << 60  # min over k of (W_k + window_end_k - start_k); "infinity" to start
        for n in nodes:
            t += time[prev][n]  # drive to n -> arrival time
            start, end = tw[n]
            if t < start:  # early: wait until the window opens
                waited += start - t
                t = start
            elif t > end:  # late: service would start after the window closes
                if not self.allow_late_arrival:
                    return False
            room = waited + end - t  # how much later we could have left the depot
            if room < slack:
                slack = room
            t += service[n]  # unload, then leave
            prev = n
        t += time[prev][0]  # drive back to the depot
        # 4) Depot hours (REQ-15): back before the depot closes.
        if t > self.close_s:
            return False
        # 5) Shift length (REQ-15): leave as late as is safe (forward time slack),
        #    which removes waiting; the shortest possible duration must fit the shift.
        delay = max(0, min(waited, slack, waited + self.close_s - t))
        return (t - self.open_s - delay) <= self.max_shift[vehicle]

    # ------------------------------------------------------------- schedules
    def schedule(self, nodes: Sequence[int], vehicle: int) -> RouteSchedule:
        """Timeline with the optimal (latest safe) depot departure."""
        # Pass 1: earliest schedule (leave at opening time).
        earliest = self.schedule_from(0, self.open_s, nodes, vehicle)
        # Pass 2: compute the safe delay D* (same formula as is_feasible) and,
        # if positive, recompute the timeline leaving D* seconds later.
        waited = 0
        slack = 1 << 60
        for st in earliest.stops:
            waited += st.wait
            end = self.tw[st.node][1]
            slack = min(slack, waited + end - st.start)
        delay = max(0, min(waited, slack, waited + self.close_s - earliest.return_depot)) if nodes else 0
        if delay == 0:
            return earliest
        return self.schedule_from(0, self.open_s + delay, nodes, vehicle)

    def schedule_from(
        self, origin: int, depart_at: int, nodes: Sequence[int], vehicle: int, start_load: int | None = None
    ) -> RouteSchedule:
        """Timeline for ``nodes`` leaving ``origin`` at ``depart_at``.

        Used for planning (origin = depot) and for live ETA updates
        (origin = the stop the driver has just completed).
        """
        load = sum(self.demand[n] for n in nodes) if start_load is None else start_load
        initial_load = load
        t = depart_at
        prev = origin
        distance = 0
        stops: list[StopTiming] = []
        for n in nodes:
            leg = self.m.distance[prev][n]  # metres from the previous point
            arrival = t + self.m.travel_time[prev][n]  # ETA at n
            start = max(arrival, self.tw[n][0])  # wait if the window is not open yet
            departure = start + self.service[n]
            load -= self.demand[n]  # load still on board after delivering n
            stops.append(
                StopTiming(
                    node=n,
                    arrival=arrival,
                    start=start,
                    departure=departure,
                    wait=start - arrival,
                    load_after=load,
                    distance_from_prev=leg,
                    late_by=max(0, start - self.tw[n][1]),
                )
            )
            distance += leg
            t = departure
            prev = n
        if nodes or origin != 0:
            distance += self.m.distance[prev][0]
            t += self.m.travel_time[prev][0]
        return RouteSchedule(
            vehicle=vehicle, stops=stops, depart_depot=depart_at, return_depot=t, distance=distance, load=initial_load
        )

    # ------------------------------------------------------------- diagnostics
    def violations(self, nodes: Sequence[int], vehicle: int) -> list[str]:
        """Every broken rule on a route, in plain language (REQ-19, REQ-25)."""
        out: list[str] = []
        if not nodes:
            return out
        v = self.req.vehicles[vehicle]
        load = sum(self.demand[n] for n in nodes)
        if load > v.capacity:
            out.append(f"Capacity: load {load} kg exceeds {v.capacity} kg on vehicle {self.req.vehicle_label(vehicle)}")
        sched = self.schedule(nodes, vehicle)
        for pos, st in enumerate(sched.stops, start=1):
            if st.late_by > 0:
                out.append(
                    f"Time window: order {self.req.order_label(st.node)} starts at {fmt_clock(st.start)}, "
                    f"after its window closes at {fmt_clock(self.tw[st.node][1])}"
                )
            lv = self.lock_vehicle[st.node]
            if lv is not None and lv != vehicle:
                out.append(f"Lock: order {self.req.order_label(st.node)} is locked to vehicle {self.req.vehicle_label(lv)}")
            lp = self.lock_position[st.node]
            if lp is not None and lp != pos:
                out.append(f"Lock: order {self.req.order_label(st.node)} is locked to position {lp}, not {pos}")
        if sched.return_depot > self.close_s:
            out.append(
                f"Depot hours: returns at {fmt_clock(sched.return_depot)}, after the depot closes at {fmt_clock(self.close_s)}"
            )
        if sched.duration > v.max_shift_s:
            out.append(
                f"Shift: route lasts {fmt_duration(sched.duration)}, over the {fmt_duration(v.max_shift_s)} "
                f"shift of vehicle {self.req.vehicle_label(vehicle)}"
            )
        return out

    def penalty(self, nodes: Sequence[int], vehicle: int) -> float:
        """Size of the violations: kg over capacity, seconds late, seconds over shift."""
        if not nodes:
            return 0.0
        over_kg = max(0, sum(self.demand[n] for n in nodes) - self.capacity[vehicle])
        sched = self.schedule(nodes, vehicle)
        late = sum(st.late_by for st in sched.stops)
        over_shift = max(0, sched.duration - self.max_shift[vehicle])
        over_close = max(0, sched.return_depot - self.close_s)
        return 1000.0 * over_kg + late + over_shift + over_close

    def unplaced_reason(self, node: int) -> str:
        """Reason shown for an order that ended up unassigned (REQ-19)."""
        lp = self.lock_position[node]
        if lp is not None:
            lv = self.lock_vehicle[node]
            return f"Lock: could not keep the stop at position {lp} on vehicle {self.req.vehicle_label(lv)}"
        if any(self.is_feasible([node], v) for v in range(len(self.capacity))):
            return "No room left: fleet capacity, time windows or shifts are used up"
        return self.singleton_reason(node)

    def singleton_reason(self, node: int) -> str:
        """Why a single order cannot be served by any vehicle (REQ-19)."""
        max_cap = max(self.capacity) if self.capacity else 0
        if self.demand[node] > max_cap:
            return f"Capacity: demand {self.demand[node]} kg exceeds the largest vehicle ({max_cap} kg)"
        lv = self.lock_vehicle[node]
        candidates = [lv] if lv is not None else range(len(self.capacity))
        if lv is not None and self.demand[node] > self.capacity[lv]:
            return "Lock: order is locked to a vehicle that cannot carry it"
        t_arr = self.open_s + self.m.travel_time[0][node]
        start = max(t_arr, self.tw[node][0])
        if start > self.tw[node][1]:
            return (
                f"Time window: earliest possible arrival {fmt_clock(t_arr)} is after the window closes "
                f"at {fmt_clock(self.tw[node][1])}"
            )
        ret = start + self.service[node] + self.m.travel_time[node][0]
        if ret > self.close_s:
            return "Depot hours: the vehicle cannot return before the depot closes"
        if all(not self.is_feasible([node], v) for v in candidates):
            return "Shift: the trip is longer than any vehicle's shift"
        return "No feasible slot within fleet capacity, time windows and shifts"


def fmt_clock(seconds: int) -> str:
    """Seconds since midnight -> 'HH:MM'."""
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    return f"{h:02d}:{rem // 60:02d}"


def fmt_duration(seconds: int) -> str:
    """Seconds -> '2 h 05 min'."""
    h, rem = divmod(int(seconds), 3600)
    return f"{h} h {rem // 60:02d} min" if h else f"{rem // 60} min"
