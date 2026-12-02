/*
 * Copyright (c) 2026-present, the Ladybird developers.
 *
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include "HeadlessTest.h"
#include <AK/Array.h>
#include <AK/LexicalPath.h>
#include <LibCore/EventLoop.h>
#include <LibCore/File.h>
#include <LibGfx/SharedImageBuffer.h>
#include <LibGfx/SystemTheme.h>
#include <LibTest/TestCase.h>
#include <LibURL/Parser.h>
#include <LibURL/URL.h>
#include <LibWebView/Application.h>
#include <LibWebView/CanonicalTraversable.h>
#include <LibWebView/HeadlessWebView.h>
#include <LibWebView/Utilities.h>
#include <LibWebView/WebContentClient.h>
#include <LibWebView/WebContentPage.h>

namespace {

class TestApplication : public Test::HeadlessApplication {
    WEB_VIEW_APPLICATION(TestApplication)

public:
    explicit TestApplication(Optional<ByteString> ladybird_binary_path)
        : Test::HeadlessApplication(move(ladybird_binary_path))
    {
    }

    virtual void create_platform_options(WebView::BrowserOptions& browser_options, WebView::RequestServerOptions&, WebView::WebContentOptions& web_content_options) override
    {
        browser_options.headless_mode.clear();
        browser_options.disable_sql_database = WebView::DisableSQLDatabase::Yes;
        // Outside test mode, the Compositor is launched from what the system probe reports.
        web_content_options.is_test_mode = WebView::IsTestMode::No;
    }
};

}

TEST_CASE(a_tab_opened_before_the_compositor_launches_paints_once_it_does)
{
    Test::HeadlessTestEnvironment environment { "TestCompositorStartup"sv };
    // A temporary profile has no facts cached by an earlier probe, so the Compositor waits for this one.
    Array arguments { "--temporary-profile"sv };
    auto app = TRY_OR_FAIL(environment.create_application<TestApplication>(arguments));
    EXPECT(!app->has_compositor_process());

    auto theme_path = LexicalPath::join(WebView::s_ladybird_resource_root, "themes"sv, "Default.ini"sv);
    auto theme = TRY_OR_FAIL(Gfx::load_system_theme(theme_path.string()));
    auto view = WebView::HeadlessWebView::create(theme, { 800, 600 });
    EXPECT(!app->has_compositor_process());

    bool painted = false;
    view->on_ready_to_paint = [&] { painted = true; };
    view->load_from_browser_ui(URL::Parser::basic_parse("data:text/html,<p>painted"sv).release_value());
    Core::EventLoop::current().spin_until([&] { return painted; });
    view->on_ready_to_paint = nullptr;

    EXPECT(app->has_compositor_process());
}

TEST_CASE(a_video_that_starts_before_the_compositor_launches_plays_once_it_does)
{
    Test::HeadlessTestEnvironment environment { "TestCompositorStartup"sv };
    Array arguments { "--temporary-profile"sv, "--enable-autoplay"sv };
    auto app = TRY_OR_FAIL(environment.create_application<TestApplication>(arguments));

    // The tests run from this directory. A page reads only the files in its own folder, so the video is put beside it.
    auto video = TRY_OR_FAIL(Core::File::open("../LibWeb/Assets/blue-with-second-in-gray-64x36.webm"sv, Core::File::OpenMode::Read));
    auto video_path = LexicalPath::join(environment.directory(), "video.webm"sv).string();
    auto video_copy = TRY_OR_FAIL(Core::File::open(video_path, Core::File::OpenMode::Write));
    TRY_OR_FAIL(video_copy->write_until_depleted(TRY_OR_FAIL(video->read_until_eof())));
    video_copy->close();
    auto page_path = LexicalPath::join(environment.directory(), "video.html"sv).string();
    auto page = TRY_OR_FAIL(Core::File::open(page_path, Core::File::OpenMode::Write));
    TRY_OR_FAIL(page->write_formatted("<video autoplay muted src=\"{}\" oncanplay=\"document.title = 'canplay'\"></video>", URL::create_with_file_scheme(video_path)->serialize()));
    page->close();

    auto theme_path = LexicalPath::join(WebView::s_ladybird_resource_root, "themes"sv, "Default.ini"sv);
    auto theme = TRY_OR_FAIL(Gfx::load_system_theme(theme_path.string()));
    auto view = WebView::HeadlessWebView::create(theme, { 800, 600 });

    bool can_play = false;
    view->on_title_change = [&](auto const& title) { can_play = title == "canplay"sv; };
    view->load_from_browser_ui(URL::create_with_file_scheme(page_path).release_value());
    EXPECT(!app->has_compositor_process());
    Core::EventLoop::current().spin_until([&] { return can_play; });
    view->on_title_change = nullptr;
}

TEST_CASE(discarding_a_provisional_page_releases_pending_backing_stores)
{
    Test::HeadlessTestEnvironment environment { "TestCompositorStartup"sv };
    auto app = TRY_OR_FAIL(environment.create_application());
    auto theme_path = LexicalPath::join(WebView::s_ladybird_resource_root, "themes"sv, "Default.ini"sv);
    auto theme = TRY_OR_FAIL(Gfx::load_system_theme(theme_path.string()));
    auto view = WebView::HeadlessWebView::create(theme, { 800, 600 });
    auto other_view = WebView::HeadlessWebView::create(theme, { 800, 600 });

    auto& client = other_view->page().client();
    VERIFY(&view->page().client() != &client);
    auto provisional_page = TRY_OR_FAIL(view->traversable().obtain_page_to_host_traversable(client));
    VERIFY(!provisional_page->displays_tab());
    Vector<Gfx::SharedImage> stores;
    for (size_t i = 0; i < 2; ++i)
        stores.append(TRY_OR_FAIL(Gfx::SharedImageBuffer::try_create({ 32, 32 })).export_shared_image());
    // These synthetic stores have no matching compositor buffers to acknowledge.
    provisional_page->did_present_backing_stores({ -1, -2 }, move(stores));

    provisional_page->discard();

    EXPECT(!provisional_page->is_open());
    EXPECT(client.page(provisional_page->id()) == nullptr);
    EXPECT(client.may_act_for_page(provisional_page->id()));
    EXPECT(other_view->page().is_open());
    EXPECT(!provisional_page->take_presented_backing_stores().has_value());
}
