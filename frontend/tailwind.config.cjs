/** @type {import('tailwindcss').Config} */
// dsh 设计语言：全部视觉令牌走 CSS variables（见 src/index.css），
// Tailwind 仅作为布局/排版工具类使用，不再扩展颜色、阴影与动画。
module.exports = {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
};
