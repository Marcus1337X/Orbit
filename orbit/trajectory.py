"""在 CSS 像素空间规划轨迹。复数的实部、虚部分别为 x、y。"""
from bisect import bisect_right
from dataclasses import dataclass
from math import exp, log2, sqrt, tanh


# 像素 / 秒、像素 / 秒²、像素 / 秒³。限制应用于连续曲线，不依赖浏览器事件频率。
LIMITS = (3800, 29000, 520000)
SEGMENTS = 20


def _split(points, t):
    """De Casteljau 分割，保留两侧的控制多边形。"""
    left, right = [points[0]], [points[-1]]
    while len(points) > 1:
        points = [a + (b - a) * t for a, b in zip(points, points[1:])]
        left.append(points[0])
        right.append(points[-1])
    return left, right[::-1]


def _value(points, t):
    if t <= 0:
        return points[0]
    if t >= 1:
        return points[-1]
    return _split(points, t)[0][-1]


def _derivative(points):
    return [(len(points) - 1) * (b - a) for a, b in zip(points, points[1:])]


def _peak(points, lower=0, depth=0):
    # 贝塞尔凸包给出导数范数上界。只细分有可能超过已知峰值的区间。
    maximum = max(map(abs, points))
    lower = max(lower, abs(points[0]), abs(points[-1]))
    if maximum <= lower * 1.002 or depth == 8:
        return maximum
    first, second = _split(points, .5)
    lower = max(lower, abs(first[-1]))
    return max(_peak(first, lower, depth + 1), _peak(second, lower, depth + 1))


def _minimum_step(parts):
    peaks = [0., 0., 0.]
    for controls in parts:
        for order in range(3):
            controls = _derivative(controls)
            peaks[order] = max(peaks[order], _peak(controls))
    return max((peak / limit) ** (1 / i) for i, (peak, limit) in enumerate(zip(peaks, LIMITS), 1))


def _inside(z, viewport):
    return 0 <= z.real < viewport[0] and 0 <= z.imag < viewport[1]


def _arc_path(start, end, viewport, rng):
    """先计算弧长表，再在每个小区间内用端点速度反解曲线参数。"""
    delta = end - start
    normal = 1j * delta / abs(delta)
    bend = min(abs(delta) * .16, 110)
    def control(t):
        center = start + t * delta
        offset = normal * rng.uniform(-bend, bend)
        while not _inside(center + offset, viewport):
            offset *= .5
        return center + offset

    points = [start, control(rng.uniform(.2, .38)), control(rng.uniform(.62, .8)), end]
    velocity = _derivative(points)
    n = 48
    speed = [abs(_value(velocity, i / (2 * n))) for i in range(2 * n + 1)]
    lengths = [0.]
    for i in range(0, n * 2, 2):
        lengths.append(lengths[-1] + (speed[i] + 4 * speed[i + 1] + speed[i + 2]) / (6 * n))

    def at(fraction):
        distance = fraction * lengths[-1]
        i = min(n - 1, max(0, bisect_right(lengths, distance) - 1))
        length = lengths[i + 1] - lengths[i]
        u = (distance - lengths[i]) / length
        t = (i + u * u * (3 - 2 * u)) / n
        t += length * u * (1 - u) * ((1 - u) / speed[2*i] - u / speed[2*i+2])
        return _value(points, t)

    return at


def _noise(rng):
    # 单位方差 OU 过程的精确离散递推，四次对称低通，不在端点填零。
    rho = exp(-5 / SEGMENTS)
    values = [complex(rng.gauss(), rng.gauss())]
    for _ in range(SEGMENTS + 8):
        values.append(rho * values[-1] + sqrt(1 - rho*rho) * complex(rng.gauss(), rng.gauss()))
    for _ in range(4):
        values = [(x + 2*y + z) / 4 for x, y, z in zip(values, values[1:], values[2:])]
    return values


def _offset(x, noise, limit):
    # 靠近任一边缘时平滑减小扰动，避免逐帧硬裁剪。
    margin = min(x, limit - x)
    return margin * tanh(noise / margin) if margin > 0 else 0.


def _knots(start, end, viewport, rng):
    at = _arc_path(start, end, viewport, rng)
    skew = rng.uniform(-.22, .22)
    amplitude = min(3., abs(end - start) * .008)
    noise = _noise(rng)
    result = [start]
    for i in range(1, SEGMENTS):
        t = i / SEGMENTS
        u = t + skew * t * (1 - t)
        # 端点前三阶导数均为零的七次 minimum-snap 时间映射。
        progress = u**4 * (35 + u * (-84 + u * (70 - 20*u)))
        signal = (4*u*(1-u))**3 * (1 + skew * (1 - 2*t))
        shift = amplitude * signal * (4*t*(1-t))**4 * noise[i]
        z = at(progress)
        result.append(z + complex(_offset(z.real, shift.real, viewport[0]),
                                  _offset(z.imag, shift.imag, viewport[1])))
    return result + [end]


def _segments(knots, viewport):
    # 每个节点共用同一组一至三阶导数。七次 Hermite 转 Bernstein，
    # 端点各四个控制点，对相邻两段同步缩放，保证凸包在视窗内。
    before = []
    after = []
    for i, p in enumerate(knots):
        if i == 0 or i == len(knots) - 1:
            before.append([p]*4)
            after.append([p]*4)
            continue
        a, b = knots[abs(i-2)], knots[i-1]
        c, d = knots[i+1], knots[i+2 if i+2 < len(knots) else i]
        v = (a - 8*b + 8*c - d) / 12
        acc = (-a + 16*b - 30*p + 16*c - d) / 12
        jerk = (-a + 2*b - 2*c + d) / 2
        offsets = []
        for sign in (-1, 1):
            offsets.extend([0, sign*v/7, sign*2*v/7 + acc/42,
                            sign*(3*v/7 + jerk/210) + acc/14])
        if not _inside(p, viewport):
            raise ValueError("轨迹超出网页视窗")
        scale = 1.
        while any(not _inside(p + scale*q, viewport) for q in offsets):
            scale *= .5
        controls = [p + scale*q for q in offsets]
        before.append(controls[:4][::-1])
        after.append(controls[4:])
    return [a + b for a, b in zip(after, before[1:])]


def _duration(delta, size, rng):
    # 将目标矩形投影到运动方向，按菲茨定律估计时长。
    distance = abs(delta)
    if not distance:
        return 0.
    width = (abs(delta.real) * size[0] + abs(delta.imag) * size[1]) / distance
    return (.105 + .078 * log2(1 + distance / max(1., width))) * rng.uniform(.93, 1.07)


@dataclass
class Motion:
    parts: list
    step: float

    @property
    def duration(self):
        return self.step * len(self.parts)

    @property
    def end(self):
        return self.parts[-1][-1]

    def position(self, elapsed):
        if elapsed >= self.duration:
            return self.end
        index, fraction = divmod(elapsed / self.step, 1)
        if index >= len(self.parts):
            return self.end
        return _value(self.parts[int(index)], fraction)

    def state(self, elapsed):
        u = len(self.parts) if elapsed >= self.duration else max(0., elapsed / self.step)
        index = min(int(u), len(self.parts) - 1)
        controls = self.parts[index]
        values = []
        for order in range(4):
            values.append(_value(controls, u - index) / self.step**order)
            controls = _derivative(controls)
        return values

    def redirect(self, elapsed, target, size, viewport, rng):
        """从已发送采样点的连续运动状态规划剩余行程，不能安全衔接时返回 None。"""
        p, v, a, j = self.state(elapsed)
        if elapsed >= self.duration:
            return plan(p, target, size, viewport, rng)
        preferred = max(_duration(target - p, size, rng), self.duration - elapsed)
        # 初始导数非零时，加长时间不一定可行。按与预期时长的差距搜索。
        for k in range(24):
            t = preferred * (1.075 ** ((-1)**k * ((k + 1)//2)))
            controls = [p, p + v*t/7, p + 2*v*t/7 + a*t*t/42,
                        p + 3*v*t/7 + a*t*t/14 + j*t**3/210] + [target]*4
            if all(_inside(q, viewport) for q in controls) and _minimum_step([controls]) <= t:
                return Motion([controls], t)
        return None


def plan(start, end, size, viewport, rng):
    if not _inside(start, viewport) or not _inside(end, viewport):
        raise ValueError("移动位置超出网页视窗")
    if start == end:
        return Motion([[start]*8], .016)
    parts = _segments(_knots(start, end, viewport, rng), viewport)
    step = max(_minimum_step(parts), _duration(end - start, size, rng) / SEGMENTS)
    return Motion(parts, step)
