#include <fcntl.h>
#include <io.h>
#define NOMINMAX
#include <windows.h>

#include <iostream>
#include <iterator>
#include <sstream>
#include <string>

#include "kson/kson.hpp"

int main()
{
    try
    {
        _setmode(_fileno(stdin), _O_BINARY);
        _setmode(_fileno(stdout), _O_BINARY);
        std::string content{std::istreambuf_iterator<char>{std::cin}, std::istreambuf_iterator<char>{}};
        if (content.empty() || content.size() > 32 * 1024 * 1024)
        {
            std::cerr << "KSH input is empty or exceeds 32 MB\n";
            return 2;
        }

        // libkson interprets a missing BOM as a legacy Shift-JIS file. Accept
        // modern UTF-8 files saved without a BOM as well.
        constexpr const char* bom = "\xEF\xBB\xBF";
        if (!content.starts_with(bom) &&
            MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, content.data(), static_cast<int>(content.size()), nullptr, 0) > 0)
            content.insert(0, bom);

        std::istringstream stream(std::move(content));
        const auto chart = kson::LoadKshChartData(stream);
        auto error = chart.error;
        if (error == kson::ErrorType::None)
            error = kson::SaveKsonChartData(std::cout, chart);
        if (error != kson::ErrorType::None)
        {
            std::cerr << kson::GetErrorString(error) << '\n';
            return 2;
        }
        return 0;
    }
    catch (const std::exception& error)
    {
        std::cerr << error.what() << '\n';
        return 2;
    }
}
