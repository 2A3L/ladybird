test("basic functionality", () => {
    expect(String.prototype.repeat).toHaveLength(1);

    expect("foo".repeat(0)).toBe("");
    expect("foo".repeat(1)).toBe("foo");
    expect("foo".repeat(2)).toBe("foofoo");
    expect("foo".repeat(3)).toBe("foofoofoo");
    expect("foo".repeat(3.1)).toBe("foofoofoo");
    expect("foo".repeat(3.5)).toBe("foofoofoo");
    expect("foo".repeat(3.9)).toBe("foofoofoo");
    expect("foo".repeat(null)).toBe("");
    expect("foo".repeat(undefined)).toBe("");
    expect("foo".repeat([])).toBe("");
    expect("foo".repeat("")).toBe("");
});

test("throws correct range errors", () => {
    expect(() => {
        "foo".repeat(-1);
    }).toThrowWithMessage(RangeError, "repeat count must be a positive number");

    expect(() => {
        "foo".repeat(Infinity);
    }).toThrowWithMessage(RangeError, "repeat count must be a finite number");

    expect(() => {
        "foo".repeat(0xffffffffff);
    }).toThrowWithMessage(RangeError, "repeat count must not overflow");

    expect(() => {
        "aa".repeat(0x80000000);
    }).toThrowWithMessage(RangeError, "repeat count must not overflow");

    expect(() => {
        "foo".repeat(2 ** 64);
    }).toThrowWithMessage(RangeError, "repeat count must not overflow");

    expect(() => {
        "a".repeat(2 ** 32 - 1);
    }).toThrowWithMessage(RangeError, "repeat count must not overflow");
});

test("UTF-16", () => {
    expect("😀".repeat(0)).toBe("");
    expect("😀".repeat(1)).toBe("😀");
    expect("😀".repeat(10)).toBe("😀😀😀😀😀😀😀😀😀😀");
    expect("\uD800a".repeat(3)).toBe("\uD800a\uD800a\uD800a");
});

test("preserves ASCII and Latin-1 code units across repetition", () => {
    const source = "This local document has repeated sections, text and links. ";
    expect(source.repeat(5)).toBe(source + source + source + source + source);
    expect("abc".repeat(2)).toBe("abcabc");
    expect("abc".repeat(3)).toBe("abcabcabc");
    expect("café\0ÿ".repeat(3)).toBe("café\0ÿcafé\0ÿcafé\0ÿ");
    expect("éabc".slice(1).repeat(3)).toBe("abcabcabc");
});

test("converts the receiver before the count", () => {
    const order = [];
    const receiver = {
        toString() {
            order.push("receiver");
            return "é";
        },
    };
    const count = {
        valueOf() {
            order.push("count");
            return 2;
        },
    };
    expect(String.prototype.repeat.call(receiver, count)).toBe("éé");
    expect(order).toEqual(["receiver", "count"]);
});
