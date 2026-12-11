target_include_directories(app PRIVATE include)

if(CONFIG_SOFLE_POWER_SAFE_RGB)
    target_sources(app PRIVATE src/sofle_rgb_engine.c)
endif()

if(CONFIG_SOFLE_OLED_HUB)
    target_sources(app PRIVATE src/sofle_oled_screen.c)
endif()
