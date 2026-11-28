// A small graphics program from three bundled modules: Window_Creation (create_window), Input (update_window_events,
// events_this_frame, get_window_resizes) and Simp (an immediate-mode 2D/3D renderer on OpenGL). It draws two colored
// halves into a 64x64 offscreen render target, reads the pixels back with pixel_read_begin/pixel_read_end to check
// what was drawn, then shows that texture in the window for 30 frames and exits by itself (or on QUIT).
// Simp is used through a named import (Simp.clear_render_target, ...), as most Simp code does: its names (Texture,
// Bitmap, Shader, ...) are generic. Offscreen drawing has the same size everywhere; the window's pixel size depends on
// display scaling (get_render_dimensions gives it).
// Needs a display: any macOS session; on Linux an X server with GLX and libGL.so (headless: Xvfb with Mesa).
// EXPECT: left half: 255 0 0 255
// EXPECT: right half: 0 0 255 255
// EXPECT: left edge (cleared, not drawn): 0 255 0 255
// EXPECT: frames shown: 30
// NEEDS-DISPLAY
// TIMEOUT: 120

#import "Basic";
#import "Math";
#import "Window_Creation";
Input :: #import "Input";
Simp  :: #import "Simp";

SIZE :: 64;

main :: () {
    window := create_window(320, 200, "oc-knowhow: Simp");
    Simp.prepare_window(window, wanted_msaa = 1);

    // 1. Draw offscreen: clear to green, then a red and a blue quad that leave 8-pixel green columns at both edges.
    target := Simp.texture_create_render_target(SIZE, SIZE, .RGBA8);
    Simp.set_render_target(*target);
    Simp.clear_render_target(0, 1, 0, 1);
    Simp.set_shader_for_color();
    Simp.immediate_begin();
    Simp.immediate_quad(8,        0, SIZE / 2, SIZE, .{1, 0, 0, 1});
    Simp.immediate_quad(SIZE / 2, 0, SIZE - 8, SIZE, .{0, 0, 1, 1});
    Simp.immediate_flush();

    // 2. Read it back. pixel_read_end blocks until the copy is done and hands over a Bitmap that we free.
    reader := Simp.pixel_read_begin(*target, .RGBA8);
    bitmap := Simp.pixel_read_end(reader);
    defer Simp.deinit(*bitmap);
    pixel :: (b: Simp.Bitmap, x: int, y: int) -> string {
        p := b.data.data + y * b.stride + x * 4;
        return tprint("% % % %", p[0], p[1], p[2], p[3]);
    }
    print("left half: %\n",  pixel(bitmap, 16, SIZE / 2));
    print("right half: %\n", pixel(bitmap, 48, SIZE / 2));
    print("left edge (cleared, not drawn): %\n", pixel(bitmap, 2, SIZE / 2));

    // 3. Show the texture in the window: the usual frame loop.
    frames := 0;
    while frames < 30 {
        Input.update_window_events();
        for Input.get_window_resizes()  Simp.update_window(it.window);
        quit := false;
        for Input.events_this_frame  if it.type == .QUIT  quit = true;
        if quit  break;

        Simp.set_render_target(window);
        Simp.clear_render_target(.1, .1, .12, 1);
        width, height := Simp.get_render_dimensions(window);
        side := cast(float) min(width, height) * 0.8;
        x0 := (width - side) / 2;
        y0 := (height - side) / 2;
        Simp.set_shader_for_images(*target);
        Simp.immediate_begin();
        Simp.immediate_quad(x0, y0, x0 + side, y0 + side, .{1, 1, 1, 1});
        Simp.immediate_flush();
        Simp.swap_buffers(window);

        reset_temporary_storage();
        frames += 1;
    }
    print("frames shown: %\n", frames);
}
