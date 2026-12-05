"""Check Unbound model scaling and execute its distance gates in py65.

Run after an unbound=yes build, from the repository root:
    python 2-build-files/test-small-models.py
Optional --before points to an archived pre-change Unbound build and checks
every blueprint byte, including the edges shared by canisters and Thargons.
Uses the existing assembler-listing/CPU harness from test-scrambled-docking.py.
No instructions are replaced; CPU stops mark the downstream rendering, scoop
and damage paths. This is a focused routine test, not a complete VICE session.
"""

import argparse
import math
from pathlib import Path
import re
import runpy


Game = runpy.run_path(str(Path(__file__).with_name("test-scrambled-docking.py")))["Game"]


def load_game(directory):
    game = Game(directory)
    listing = (directory / "compile.txt").read_text(encoding="utf-8")
    ships = int(re.search(r"^S\.SHIPS &([0-9A-F]+)", listing, re.M)[1], 16)
    game.load(directory / "SHIPS.bin", ships)
    return game, ships


def word(memory, address, value):
    memory[address:address + 2] = [value & 255, value >> 8]


def position(memory, address, values, signs=(0, 0, 0)):
    for axis, value in enumerate(values):
        word(memory, address + 3 * axis, value)
        memory[address + 3 * axis + 2] = signs[axis]


def blueprints(game, ships, before):
    s = game.symbols
    for name, radius, last_model in (("MISSILE", 12, 4), ("CANISTER", 10, 7)):
        p = s["SHIP_" + name]
        assert game.ram[p + 1:p + 3] == [radius * radius & 255, radius * radius >> 8]
        assert game.ram[p + 13] == last_model
    if before is None:
        return
    old, old_ships = load_game(before)
    assert old_ships == ships
    expected = bytearray((before / "SHIPS.bin").read_bytes())
    for name, scale, last_model in (("MISSILE", 0.3, 4), ("CANISTER", 0.5, 7)):
        p = old.symbols["SHIP_" + name] - ships
        radius = math.isqrt(int.from_bytes(expected[p + 1:p + 3], "little"))
        scaled_radius = math.floor(radius * scale + 0.5)
        expected[p + 1:p + 3] = (scaled_radius ** 2).to_bytes(2, "little")
        expected[p + 13] = last_model
        for kind, stride, count, coords, visibility in (
            ("VERTICES", 6, expected[p + 8] // 6, (0, 1, 2), 3),
            ("EDGES", 4, expected[p + 9], (), 0),
            ("FACES", 4, expected[p + 12] // 4, (1, 2, 3), 0),
        ):
            start = old.symbols["SHIP_" + name + "_" + kind] - ships
            for i in range(count):
                q = start + stride * i
                for axis in coords:
                    expected[q + axis] = math.floor(expected[q + axis] * scale + 0.5)
                v = expected[q + visibility] & 31
                if v != 31:
                    expected[q + visibility] = (expected[q + visibility] & 224) | math.floor(v * scale + 0.5)
    assert bytes(expected) == bytes(game.ram[ships:ships + len(expected)]), "Unexpected blueprint change"


def visibility_tests(game, ships):
    s = game.symbols
    for kind in range(1, 34):
        p = int.from_bytes(bytes(game.ram[ships + 2 * (kind - 1):ships + 2 * kind]), "little")
        threshold = {1: 5, 5: 8}.get(kind, max(16, game.ram[p + 13] + 1))
        for high in range(193):
            # Both sides of the half-page detail threshold, and the full page.
            lows = (1, 127, 128, 255) if high in (0, 4, 5, 7, 8, 15, 16, threshold - 1, threshold) else (127,)
            for low in lows:
                for exploding in (0, 32):
                    cpu = game.cpu(TYPE=kind, XX4=31)
                    word(cpu.memory, s["XX0"], p)
                    position(cpu.memory, s["XX1"], (0, 0, high * 256 + low))
                    cpu.memory[s["XX1"] + 31] = exploding
                    path = game.run(cpu, "LL10", ("LL14", "LL17", "SHPPT"))
                    expected = "LL14" if high >= 192 else "LL17" if exploding or high < threshold else "SHPPT"
                    assert path == expected, (kind, high, low, exploding, path, expected)
                    if path == "LL17":
                        assert cpu.memory[s["XX4"]] == (high * 2 + low // 128 if high < 16 else 31)


def scoop_tests(game):
    s = game.symbols
    distances = (0, 1, 30, 31, 32, 33, 63, 64, 127, 128, 255, 256)
    for kind in range(1, 34):
        for axis in range(3):
            for distance in distances:
                for status in (0, 32, 128):
                    cpu = game.cpu(TYPE=kind)
                    xyz = [0, 0, 0]
                    xyz[axis] = distance
                    position(cpu.memory, s["INWK"], xyz)
                    cpu.memory[s["INWK"] + 31] = status
                    path = game.run(cpu, "MAProximity", ("MA65", "ISDK", "scoopDistancePassed"))
                    limit = 32 if kind == 5 else 128 if kind == 2 else 64
                    expected = "MA65" if status or kind == 1 or distance >= limit else "ISDK" if kind == 2 else "scoopDistancePassed"
                    assert path == expected, (kind, axis, distance, status, path, expected)
    # Real scoop selection still requires fitted scoops and an object below us.
    for distance in (31, 32):
        for scoops in (0, 255):
            for below in (0, 128):
                cpu = game.cpu(TYPE=5, BST=scoops)
                position(cpu.memory, s["INWK"], (distance, distance, distance), (0, below, 0))
                path = game.run(cpu, "MAProximity", ("MA65", "MA58", "oily"))
                expected = "MA65" if distance >= 32 else "oily" if scoops and below else "MA58"
                assert path == expected


def fuse_tests(game):
    s = game.symbols
    paths = []
    for axis in range(3):
        for distance in (0, 12, 31, 32, 63, 64, 127, 128, 255, 256, 257, 511):
            for sign in (0, 128):
                xyz, signs = [0, 0, 0], [0, 0, 0]
                xyz[axis], signs[axis] = distance, sign
                cpu = game.cpu()
                position(cpu.memory, s["INWK"], xyz, signs)
                path = game.run(cpu, "TA34", ("TN4", "TA873"))
                assert path == ("TA873" if distance < 256 else "TN4")
                paths.append(path)
                cpu = game.cpu(ECMA=0)
                position(cpu.memory, s["INWK"], xyz, signs)
                cpu.memory[s["INWK"] + 32] = 0x84  # AI on, target slot 2
                target = 0x1000  # Isolated fixture data, not a game-code address
                cpu.memory[target:target + 37] = [0] * 37
                word(cpu.memory, s["UNIV"] + 4, target)
                path = game.run(cpu, "TA18", ("TA64", "AIRealMissileDamage", "TA352"))
                assert path == ("AIRealMissileDamage" if distance < 256 else "TA64")
                paths.append(path)
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-dir", type=Path, default=Path("3-assembled-output"))
    parser.add_argument("--before", type=Path)
    args = parser.parse_args()
    game, ships = load_game(args.build_dir)
    blueprints(game, ships, args.before)
    visibility_tests(game, ships)
    scoop_tests(game)
    paths = fuse_tests(game)
    if args.before:
        old, _ = load_game(args.before)
        assert fuse_tests(old) == paths
    print(f"PASS: blueprints and {game.count} assembled-code distance/fuse scenarios")
    for name, limit in (("R%", 0x4000), ("F%", 0xCE00)):
        end = game.symbols[name]
        print(f"{name}=${end:04X}; usable bytes before strict limit: {limit - end - 1}")


if __name__ == "__main__":
    main()
