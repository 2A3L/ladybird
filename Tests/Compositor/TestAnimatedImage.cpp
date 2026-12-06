/*
 * Copyright (c) 2026-present, the Ladybird developers.
 *
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <Compositor/AnimatedImage.h>
#include <LibGfx/Bitmap.h>
#include <LibTest/TestCase.h>

static constexpr Gfx::IntSize frame_size { 1, 1 };

static Vector<NonnullRefPtr<Gfx::Bitmap>> make_frame_batch()
{
    auto bitmap = MUST(Gfx::Bitmap::create(Gfx::BitmapFormat::BGRA8888, frame_size));
    bitmap->set_pixel(0, 0, Color::Black);
    return { bitmap, bitmap, bitmap, bitmap };
}

static Compositor::AnimatedImage animation_showing_the_first_decoded_frame(MonotonicTime start)
{
    Compositor::AnimatedImage image({
        .session_id = 7,
        .size = frame_size,
        .color_space = {},
        .frame_durations_in_milliseconds = { 20, 20, 20, 20, 20, 20, 20, 20, 20, 20 },
    });
    image.start(start);
    EXPECT_EQ(image.take_frame_request(start).value().start_frame_index, 1u);
    EXPECT(image.receive_frames(make_frame_batch(), false));
    EXPECT(image.advance_to(start + AK::Duration::from_milliseconds(20)));
    EXPECT_EQ(image.shown_frame_index(), 1u);
    return image;
}

TEST_CASE(discard_prefetched_frames_keeps_the_shown_frame_and_drops_a_late_hidden_reply)
{
    auto start = MonotonicTime::now();
    auto image = animation_showing_the_first_decoded_frame(start);
    auto shown_frame_id = image.shown_frame().value().id();
    EXPECT_EQ(image.take_frame_request(start + AK::Duration::from_milliseconds(20)).value().start_frame_index, 5u);

    image.discard_prefetched_frames();
    auto later = start + AK::Duration::from_milliseconds(80);
    EXPECT_EQ(image.frame_index_at(later), 4u);
    EXPECT_EQ(image.shown_frame().value().id(), shown_frame_id);
    EXPECT_EQ(image.session_id(), 7);
    EXPECT(!image.advance_to(later));
    EXPECT(image.has_pending_frames_to_discard());
    EXPECT(!image.take_frame_request(later).has_value());

    EXPECT(!image.receive_frames(make_frame_batch(), false));
    EXPECT(!image.has_pending_frames_to_discard());
    EXPECT(!image.advance_to(start + AK::Duration::from_milliseconds(100)));
    EXPECT_EQ(image.take_frame_request(later).value().start_frame_index, 4u);
}

TEST_CASE(discard_prefetched_frames_keeps_a_late_reply_when_the_image_is_drawn_again)
{
    auto start = MonotonicTime::now();
    auto image = animation_showing_the_first_decoded_frame(start);
    EXPECT_EQ(image.take_frame_request(start + AK::Duration::from_milliseconds(20)).value().start_frame_index, 5u);

    image.discard_prefetched_frames();
    EXPECT(image.receive_frames(make_frame_batch(), true));
    EXPECT(!image.has_pending_frames_to_discard());
    EXPECT(image.advance_to(start + AK::Duration::from_milliseconds(100)));
    EXPECT_EQ(image.shown_frame_index(), 5u);
}

TEST_CASE(discarding_prefetch_does_not_leave_a_failed_or_lost_decoder_request_pending)
{
    auto start = MonotonicTime::now();
    auto image = animation_showing_the_first_decoded_frame(start);
    auto later = start + AK::Duration::from_milliseconds(20);
    EXPECT(image.take_frame_request(later).has_value());
    image.discard_prefetched_frames();
    image.decoding_failed();
    EXPECT(!image.has_pending_frames_to_discard());

    EXPECT(image.take_frame_request(later).has_value());
    image.discard_prefetched_frames();
    image.lose_decoder();
    EXPECT(!image.has_pending_frames_to_discard());
    EXPECT(!image.take_frame_request(later).has_value());
    EXPECT_EQ(image.shown_frame_index(), 1u);
}
