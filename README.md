<p align="center"><img src="docs/naga-studio.svg" width="84" height="84" alt="Иконка Naga Studio"></p>

<h1 align="center">Naga Studio</h1>

<p align="center">Настройка аппаратной памяти Razer Naga Pro (RZ01-0342) на macOS и Ubuntu</p>

<p align="center"><a href="https://github.com/b0wer/razer-naga-studio/releases/latest">Скачать релиз</a> · <a href="https://b0wer.github.io/razer-naga-studio/">Руководство</a> · <a href="https://b0wer.github.io/razer-naga-studio/#сборка-и-проверка">Сборка из исходников</a></p>

<a href="docs/screenshots/buttons.png"><img src="docs/screenshots/buttons.png" width="100%" alt="Редактор кнопок Naga Studio с выбранной кнопкой на панели из 12 клавиш"></a>

## 📦 Установка

| Система | Установочный файл |
| --- | --- |
| macOS 27 · Apple Silicon | [Скачать ZIP](https://github.com/b0wer/razer-naga-studio/releases/download/v1.2.4/Naga-Studio-1.2.4-macOS-arm64.zip) |
| Linux · Ubuntu 26.04 | [Скачать DEB](https://github.com/b0wer/razer-naga-studio/releases/download/v1.2.4/naga-studio_1.2.4_all.deb) |

[Инструкции для macOS и Linux](https://b0wer.github.io/razer-naga-studio/#запуск)

## 🖱 Что можно настроить

| | |
| --- | --- |
| **Кнопки** | Панели на 2, 6 и 12 кнопок, основной слой и Hypershift, сочетания клавиш и действия мыши. |
| **Сенсор и питание** | Ступени DPI, частота опроса, высота отрыва, заряд и таймер сна. |
| **Подсветка** | Цвет, эффекты и яркость для колеса, логотипа и панели на 12 кнопок. |
| **Макросы и профили** | Запись последовательностей, назначение на кнопки, импорт и экспорт аппаратных профилей. |

Приложение автоматически определяет USB, HyperSpeed и Bluetooth. Многошаговые макросы, Hypershift и некоторые настройки сенсора доступны по кабелю и через приёмник. [Сравнение режимов](docs/Руководство.md#какие-настройки-доступны)

## 🖼 Скриншоты

<table>
  <tr>
    <th width="33%">Сенсор и питание</th>
    <th width="33%">Подсветка</th>
    <th width="33%">Макросы</th>
  </tr>
  <tr>
    <td><a href="docs/screenshots/sensor.png"><img src="docs/screenshots/sensor.png" alt="Ступени DPI и частота опроса"></a></td>
    <td><a href="docs/screenshots/lighting.png"><img src="docs/screenshots/lighting.png" alt="Двухцветное дыхание и яркость подсветки"></a></td>
    <td><a href="docs/screenshots/macros.png"><img src="docs/screenshots/macros.png" alt="Редактор последовательности макроса"></a></td>
  </tr>
</table>

Скриншоты сняты в Naga Studio 1.2.4 с демонстрационными настройками. Нажмите на изображение, чтобы открыть его в полном размере.

## 📚 Документация

- [Руководство пользователя, сборка и тесты](docs/Руководство.md)
- [Результаты аппаратных проверок](Проверка.md)
- [Протокол управления](linux/PROTOCOL.md)
- [Происхождение кода и лицензии](docs/Руководство.md#основа-и-лицензии)
