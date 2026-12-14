// Independent wire-format oracle shared by native release QA and the website collector.
function expected(seed) {
    const octets = seed.match(/../g).map(pair => parseInt(pair, 16));
    const coord = i => 256 * octets[i] + octets[i + 1] - 32768;
    const x = coord(0), y = coord(2), position = [x, y, coord(4)];
    const manual = [x + octets[7] + 1, y], mission = [x, y - octets[8] - 1];
    const single = [[manual, null], [null, mission]];
    if (octets[10] % 2) single.reverse();
    const rows = [[null, null], ...single, [manual, mission], [null, mission]].map((pins, i) =>
        [octets[11] + i, i === 3 ? 'paused' : 'tracking', position, pins[0], pins[1], i === 3 ? null : octets[6]]);
    rows.push(null, [octets[11] + 6, 'waiting', null, null, null, null]);
    return JSON.stringify(rows);
}
export default {expected};
