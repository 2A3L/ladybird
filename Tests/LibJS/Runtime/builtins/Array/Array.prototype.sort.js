describe("Array.prototype.sort", () => {
    test("basic functionality", () => {
        expect(Array.prototype.sort).toHaveLength(1);

        var arr = ["c", "b", "d", "a"];
        expect(arr.sort()).toEqual(arr);
        expect(arr).toEqual(["a", "b", "c", "d"]);

        arr = ["aa", "a"];
        expect(arr.sort()).toEqual(arr);
        expect(arr).toEqual(["a", "aa"]);

        arr = [1, 0];
        expect(arr.sort()).toBe(arr); // should be exactly same object
        expect(arr).toEqual([0, 1]);

        // numbers are sorted as strings
        arr = [205, -123, 22, 200, 3, -20, -2, -1, 25, 2, 0, 1];
        expect(arr.sort()).toEqual([-1, -123, -2, -20, 0, 1, 2, 200, 205, 22, 25, 3]);

        // mix of data, including empty slots and undefined
        arr = ["2", Infinity, null, null, , undefined, 5, , undefined, null, 54, "5"];
        expect(arr.sort()).toEqual(["2", 5, "5", 54, Infinity, null, null, null, undefined, undefined, , ,]);
        expect(arr.length).toEqual(12);

        // undefined compare function
        arr = ["2", Infinity, null, null, , undefined, 5n, , undefined, null, 54, "5"];
        expect(arr.sort(undefined)).toEqual(["2", 5n, "5", 54, Infinity, null, null, null, undefined, undefined, , ,]);
        expect(arr.length).toEqual(12);

        // numeric data with compare function to sort numerically
        arr = [50, 500, 5, Infinity, -Infinity, 0, 10, -10, 1, -1, 5, 0, 15, Infinity];
        expect(arr.sort((a, b) => a - b)).toEqual([
            -Infinity,
            -10,
            -1,
            0,
            0,
            1,
            5,
            5,
            10,
            15,
            50,
            500,
            Infinity,
            Infinity,
        ]);
        expect(arr.length).toEqual(14);

        // numeric data with compare function to sort reverse numerically
        arr = [50, 500, 5, Infinity, -Infinity, 0, 10, -10, 1, -1, 5, 0, 15, Infinity];
        expect(arr.sort((a, b) => b - a)).toEqual([
            Infinity,
            Infinity,
            500,
            50,
            15,
            10,
            5,
            5,
            1,
            0,
            0,
            -1,
            -10,
            -Infinity,
        ]);

        // small/edge cases
        expect([].sort()).toEqual([]);
        expect([5].sort()).toEqual([5]);
        expect([5, 5].sort()).toEqual([5, 5]);
        expect([undefined].sort()).toEqual([undefined]);
        expect([undefined, undefined].sort()).toEqual([undefined, undefined]);
        expect([,].sort()).toEqual([,]);
        expect([, ,].sort()).toEqual([, ,]);
        expect([5, ,].sort()).toEqual([5, ,]);
        expect([, , 5].sort()).toEqual([5, , ,]);

        // sorting should be stable
        arr = [
            { sorted_key: 2, other_property: 1 },
            { sorted_key: 2, other_property: 2 },
            { sorted_key: 1, other_property: 3 },
        ];
        arr.sort((a, b) => a.sorted_key - b.sorted_key);
        expect(arr[1].other_property == 1);
        expect(arr[2].other_property == 2);
    });

    test("sorting a frozen singleton returns the array", () => {
        const array = Object.freeze([1]);
        expect(array.sort()).toBe(array);
        expect(() => array.sort(null)).toThrow(TypeError);
        expect(() => Object.freeze([1, 2]).sort()).toThrow(TypeError);
    });

    test("sorting a singleton array-like only reads its length", () => {
        const accesses = [];
        const object = new Proxy(
            { 0: 1, length: 1 },
            {
                get(target, property) {
                    accesses.push(property);
                    return target[property];
                },
                has(target, property) {
                    accesses.push(property);
                    return property in target;
                },
                set(target, property) {
                    accesses.push(property);
                    return false;
                },
            }
        );
        expect(Array.prototype.sort.call(object)).toBe(object);
        expect(accesses).toEqual(["length"]);
    });

    test("that it makes no unnecessary calls to compare function", () => {
        expectNoCallCompareFunction = function (a, b) {
            expect().fail();
        };

        expect([].sort(expectNoCallCompareFunction)).toEqual([]);
        expect([1].sort(expectNoCallCompareFunction)).toEqual([1]);
        expect([1, undefined].sort(expectNoCallCompareFunction)).toEqual([1, undefined]);
        expect([undefined, undefined].sort(expectNoCallCompareFunction)).toEqual([undefined, undefined]);
        expect([, , 1, ,].sort(expectNoCallCompareFunction)).toEqual([1, , , ,]);
        expect([undefined, , 1, , undefined, ,].sort(expectNoCallCompareFunction)).toEqual([
            1,
            undefined,
            undefined,
            ,
            ,
            ,
        ]);
    });

    test("that it works on non-arrays", () => {
        var obj = { length: 0 };
        expect(Array.prototype.sort.call(obj)).toBe(obj);
        expect(obj).toEqual({ length: 0 });

        obj = { 0: 1, length: 0 };
        expect(Array.prototype.sort.call(obj, undefined)).toBe(obj);
        expect(obj).toEqual({ 0: 1, length: 0 });

        obj = { 0: 3, 1: 2, 2: 1, 3: 0, length: 2 };
        expect(Array.prototype.sort.call(obj)).toBe(obj);
        expect(obj).toEqual({ 0: 2, 1: 3, 2: 1, 3: 0, length: 2 });

        obj = { 0: 3, 1: 2, 2: 1, a: "b", hello: "friends!", length: 2 };
        expect(Array.prototype.sort.call(obj)).toBe(obj);
        expect(obj).toEqual({ 0: 2, 1: 3, 2: 1, a: "b", hello: "friends!", length: 2 });

        obj = { 0: 2, 1: 3, 2: 1, a: "b", hello: "friends!", length: 2 };
        expect(
            Array.prototype.sort.call(obj, (a, b) => {
                expect(a == 2 || a == 3).toBeTrue();
                expect(b == 2 || b == 3).toBeTrue();
                return b - a;
            })
        ).toBe(obj);
        expect(obj).toEqual({ 0: 3, 1: 2, 2: 1, a: "b", hello: "friends!", length: 2 });
    });

    test("that it handles abrupt completions correctly", () => {
        class TestError extends Error {
            constructor() {
                super();
                this.name = "TestError";
            }
        }

        arr = [1, 2, 3];
        expect(() =>
            arr.sort((a, b) => {
                throw new TestError();
            })
        ).toThrow(TestError);

        class DangerousToString {
            toString() {
                throw new TestError();
            }
        }
        arr = [new DangerousToString(), new DangerousToString()];
        expect(() => arr.sort()).toThrow(TestError);
    });

    test("that it does not use deleteProperty unnecessarily", () => {
        var obj = new Proxy(
            { 0: 5, 1: 4, 2: 3, length: 3 },
            {
                deleteProperty: function (target, property) {
                    expect().fail();
                },
            }
        );
        Array.prototype.sort.call(obj);
    });

    test("merges two disjoint runs with few additional comparisons", () => {
        const length = 257;
        const numbers = Array.from({ length }, (_, i) => (i + 173) % length);
        let calls = 0;
        numbers.sort((a, b) => {
            ++calls;
            return a - b;
        });
        expect(numbers).toEqual(Array.from({ length }, (_, i) => i));
        expect(calls).toBeLessThan(length + 32);
    });

    for (const [leftOffset, rightOffset, leftBoundary] of [[40, 0, 40], [0, 40, 41]]) {
        test(`compares the end of the winning ${leftOffset === 0 ? "left" : "right"} run once`, () => {
            const left = Array.from({ length: 64 }, (_, i) => ({ key: leftOffset + i, run: "left" }));
            const right = Array.from({ length: 64 }, (_, i) => ({ key: rightOffset + i, run: "right" }));
            const values = left.concat(right);
            const expected = [];
            for (let key = 0; key < 104; ++key) {
                expected.push(...values.filter(item => item.key === key));
            }

            let boundaryCalls = 0;
            values.sort((a, b) => {
                if (a.run === "right" && a.key === 40 && b.run === "left" && b.key === leftBoundary) {
                    ++boundaryCalls;
                }
                return a.key - b.key;
            });
            expect(values).toEqual(expected);
            expect(boundaryCalls).toBe(1);
        });
    }

    test("merges alternating short streaks without repeatedly starting searches", () => {
        const width = 9;
        const expected = Array.from({ length: 32 * width }, (_, i) => i);
        const left = expected.filter(i => Math.floor(i / width) % 2 === 0);
        const right = expected.filter(i => Math.floor(i / width) % 2 === 1);
        const values = left.concat(right);
        let calls = 0;
        values.sort((a, b) => {
            ++calls;
            return a - b;
        });
        expect(values).toEqual(expected);
        expect(calls).toBeLessThan(2 * values.length);
    });

    test("preserves equal values in a long descending input", () => {
        const objects = Array.from({ length: 96 }, (_, i) => ({
            key: 47 - Math.floor(i / 2),
            index: i,
        }));
        objects.sort((a, b) => a.key - b.key);
        expect(objects.map(item => item.index)).toEqual(
            Array.from({ length: 96 }, (_, i) => 94 - 2 * Math.floor(i / 2) + (i % 2))
        );
    });

    test("stops comparing when a comparator throws during a long sort", () => {
        const values = Array.from({ length: 257 }, (_, i) => (i * 17) % 257);
        const original = values.slice();
        let calls = 0;
        expect(() =>
            values.sort((a, b) => {
                if (++calls === 300) throw new TypeError("stop sorting");
                return a - b;
            })
        ).toThrowWithMessage(TypeError, "stop sorting");
        expect(calls).toBe(300);
        expect(values).toEqual(original);
    });

    test("inconsistent comparators sort the way websites expect", () => {
        const numbers = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12];
        const reversed = numbers.toReversed();

        expect([1, 2].sort(() => 1)).toEqual([1, 2]);
        expect([1, 2].sort(() => -1)).toEqual([2, 1]);
        expect(numbers.slice().sort(() => 1)).toEqual(numbers);
        expect(numbers.slice().sort(() => -1)).toEqual(reversed);
        expect(numbers.toSorted(() => 1)).toEqual(numbers);
        expect(numbers.toSorted(() => -1)).toEqual(reversed);

        const longNumbers = Array.from({ length: 67 }, (_, i) => i);
        expect(longNumbers.toSorted(() => 1)).toEqual(longNumbers);
        expect(longNumbers.toSorted(() => -1)).toEqual(longNumbers.toReversed());

        // A comparator that returns a boolean never reports "less than".
        expect(reversed.slice().sort((a, b) => a > b)).toEqual(reversed);
        expect(numbers.slice().sort((a, b) => a < b)).toEqual(numbers);

        // A comparator that only looks at its first argument.
        expect([1, 2, 3, 4, 5].sort(a => (a === 3 ? -1 : 1))).toEqual([3, 1, 2, 4, 5]);
        expect([1, 2, 3, 4, 5].sort(a => (a === 3 ? 1 : -1))).toEqual([5, 4, 2, 1, 3]);
    });
});
