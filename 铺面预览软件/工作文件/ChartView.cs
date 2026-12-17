using System;
using System.Collections.Generic;
using System.Globalization;
using System.Windows;
using System.Windows.Media;

namespace ChartPreview
{
    internal sealed class ChartView : FrameworkElement
    {
        private const double MarginX = 13;
        private const double MinimumColumnWidth = 116;
        private const double TrackWidth = 52;
        private const double RailWidth = 7;
        private const double KeyAreaWidth = TrackWidth - 2 * RailWidth;
        private const double RibbonWidth = 7;
        private const double SlamHeight = 4.5;
        private static readonly Pen GridLine = MakePen("#373737", 0.7);
        private static readonly Pen BeatLine = MakePen("#191919", 0.6);
        private static readonly Pen BarLine = MakePen("#484848", 0.7);
        private static readonly Pen LeftEdge = MakePen("#276070", 0.7);
        private static readonly Pen RightEdge = MakePen("#67254C", 0.7);
        private static readonly Brush Track = MakeBrush("#000000");
        private static readonly Brush LeftRail = MakeBrush("#001019");
        private static readonly Brush RightRail = MakeBrush("#19000D");
        private static readonly Brush LabelBrush = MakeBrush("#BFBFBF");
        private static readonly Brush BpmBrush = MakeBrush("#97F851");
        private static readonly Brush BtChip = MakeBrush("#E4EBEC");
        private static readonly Brush FxChip = MakeBrush("#FF8C20");
        private static readonly Brush BtHold = Band(
            Stop("#D4EFF5", 0), Stop("#839EAA", 0.12), Stop("#9EB2BC", 0.22),
            Stop("#A6BAC3", 0.78), Stop("#C7E3E8", 0.92), Stop("#6B8692", 1));
        private static readonly Brush FxHold = Band(
            Stop("#C8B18A", 0), Stop("#BD8035", 0.07), Stop("#8B4B19", 0.26),
            Stop("#6B2B0B", 0.46), Stop("#6B2B0B", 0.54), Stop("#8B4B19", 0.74),
            Stop("#BD8035", 0.93), Stop("#C8B18A", 1));
        private static readonly Brush[] LaserRibbon = { MakeBrush("#B30082D9"), MakeBrush("#B3BC0088") };
        private static readonly Brush LaserOverlap = MakeBrush("#96FFFFFF");
        private static readonly Pen[] LaserMarker = { MakePen("#0082D9", 0.85), MakePen("#BC0088", 0.85) };
        private static readonly Typeface Mono = new Typeface("Consolas");
        private Chart chart;
        private int perColumn = 1;
        private double viewportWidth, viewportOffset, columnSpan, columnWidth = MinimumColumnWidth;
        private bool equalMeasures = true;
        public bool EqualMeasures
        {
            get { return equalMeasures; }
            set { if (equalMeasures != value) { equalMeasures = value; InvalidateVisual(); } }
        }

        public int MeasureCount { get { return chart == null ? 0 : chart.Measures.Count; } }
        public double Step { get { return columnWidth; } }
        private int Columns { get { return (MeasureCount + perColumn - 1) / perColumn; } }

        public double OffsetForMeasure(int measure)
        {
            return Math.Max(0, measure / perColumn * columnWidth);
        }

        public int FirstVisibleMeasure()
        {
            return Math.Min(Math.Max(0, MeasureCount - 1), ColumnAt(viewportOffset + 0.001) * perColumn);
        }

        public int LastVisibleMeasure()
        {
            return Math.Min(MeasureCount, (ColumnAt(viewportOffset + viewportWidth - 2 * MarginX - 0.001) + 1) * perColumn);
        }

        public void Show(Chart value, int measuresPerColumn)
        {
            chart = value;
            perColumn = measuresPerColumn;
            columnSpan = 0;
            for (int first = 0; first < MeasureCount; first += perColumn)
            {
                int last = Math.Min(MeasureCount, first + perColumn);
                var finalMeasure = chart.Measures[last - 1];
                double remaining = (perColumn - (last - first)) * (finalMeasure.End - finalMeasure.Start);
                columnSpan = Math.Max(columnSpan, finalMeasure.End - chart.Measures[first].Start + remaining);
            }
            UpdateWidth();
            InvalidateVisual();
        }

        public void SetViewport(double offset, double width)
        {
            viewportOffset = offset;
            if (Math.Abs(viewportWidth - width) > 0.01)
            {
                viewportWidth = width;
                double usableWidth = Math.Max(0, width - 2 * MarginX);
                double visibleColumns = Math.Max(1, Math.Floor(usableWidth / MinimumColumnWidth));
                columnWidth = Math.Max(MinimumColumnWidth, usableWidth / visibleColumns);
                UpdateWidth();
            }
            InvalidateVisual();
        }

        private void UpdateWidth()
        {
            // WPF rounds layout to physical pixels, so the navigation also allows fractional widths.
            Width = Columns == 0 ? 1 : Columns * columnWidth + 2 * MarginX;
        }

        private int ColumnAt(double position)
        {
            return Math.Max(0, (int)Math.Floor(position / columnWidth));
        }

        protected override void OnRender(DrawingContext dc)
        {
            if (chart == null || RenderSize.Height < 40 || viewportWidth <= 2 * MarginX) return;
            int start = ColumnAt(viewportOffset);
            int end = Math.Min(Columns - 1, ColumnAt(viewportOffset + viewportWidth - 2 * MarginX));
            dc.PushClip(new RectangleGeometry(new Rect(viewportOffset + MarginX, 0,
                viewportWidth - 2 * MarginX, RenderSize.Height)));
            for (int i = start; i <= end; i++)
                DrawColumn(dc, i);
            dc.Pop();
        }

        // Map each measure separately. Keep the original pulse positions for
        // timing and interpolate only the vertical preview coordinate.
        private double MeasurePosition(double pulse, int first, int last)
        {
            int index = first;
            while (index + 1 < last && pulse >= chart.Measures[index].End) index++;
            var measure = chart.Measures[index];
            return index - first + (pulse - measure.Start) / (measure.End - measure.Start);
        }

        private void DrawColumn(DrawingContext dc, int column)
        {
            int first = column * perColumn, last = Math.Min(MeasureCount, first + perColumn);
            double x = MarginX + (column + 0.5) * columnWidth - TrackWidth / 2;
            double top = 18, bottom = RenderSize.Height - 18;
            double start = chart.Measures[first].Start, end = chart.Measures[last - 1].End;
            double measureHeight = (bottom - top) / perColumn;
            Func<double, double> y = pulse => bottom - (equalMeasures
                ? MeasurePosition(pulse, first, last) * measureHeight
                : (pulse - start) * (bottom - top) / columnSpan);
            double chartTop = y(end);
            dc.DrawRectangle(Track, null, new Rect(x, chartTop, TrackWidth, bottom - chartTop));
            dc.DrawRectangle(LeftRail, null, new Rect(x, chartTop, RailWidth, bottom - chartTop));
            dc.DrawRectangle(RightRail, null, new Rect(x + TrackWidth - RailWidth, chartTop, RailWidth, bottom - chartTop));
            for (int lane = 0; lane <= 4; lane++)
            {
                double lineX = x + RailWidth + lane * KeyAreaWidth / 4;
                Pen pen = lane == 0 ? LeftEdge : lane == 4 ? RightEdge : GridLine;
                dc.DrawLine(pen, new Point(lineX, chartTop), new Point(lineX, bottom));
            }
            dc.DrawLine(LeftEdge, new Point(x, chartTop), new Point(x, bottom));
            dc.DrawLine(RightEdge, new Point(x + TrackWidth, chartTop), new Point(x + TrackWidth, bottom));

            for (int m = first; m < last; m++)
            {
                var measure = chart.Measures[m];
                double measureY = y(measure.Start);
                dc.DrawLine(BarLine, new Point(x, measureY), new Point(x + TrackWidth, measureY));
                if (measure.Beat * (measureY - y(measure.End)) / (measure.End - measure.Start) >= 3)
                    for (double beat = measure.Start + measure.Beat; beat < measure.End - 0.001; beat += measure.Beat)
                        dc.DrawLine(BeatLine, new Point(x, y(beat)), new Point(x + TrackWidth, y(beat)));
                Label(dc, (m + 1).ToString("D2"), x - 11, measureY, LabelBrush, true);
            }
            dc.DrawLine(BarLine, new Point(x, chartTop), new Point(x + TrackWidth, chartTop));
            if (last < MeasureCount)
                Label(dc, (last + 1).ToString("D2"), x - 11, chartTop, LabelBrush, true);

            foreach (var bpm in chart.Bpms)
                if (bpm.Pulse >= start && bpm.Pulse < end)
                    Label(dc, bpm.Bpm.ToString("0.##", CultureInfo.InvariantCulture), x + TrackWidth + 6, y(bpm.Pulse), BpmBrush, false);

            // Bodies precede heads so dense holds cannot hide the short notes.
            foreach (bool fx in new[] { true, false })
            {
                foreach (var note in chart.Buttons)
                    if (note.Fx == fx && note.Length > 0)
                        DrawHold(dc, note, x + RailWidth, start, end, y);
                foreach (var note in chart.Buttons)
                    if (note.Fx == fx && note.Pulse >= start && note.Pulse < end)
                        DrawHead(dc, note, x + RailWidth, y(note.Pulse));
            }
            foreach (var note in chart.Buttons)
                if (note.Length > 0 && note.Pulse + note.Length >= start && note.Pulse + note.Length < end)
                    DrawTail(dc, note, x + RailWidth, y(note.Pulse + note.Length));

            var lasers = new[] { new GeometryGroup { FillRule = FillRule.Nonzero }, new GeometryGroup { FillRule = FillRule.Nonzero } };
            foreach (var laser in chart.Lasers)
            {
                if (laser.Points[0].Pulse >= end || laser.Points[laser.Points.Count - 1].Pulse < start) continue;
                lasers[laser.Side].Children.Add(LaserGeometry(laser, x, first, last, start, end, y));
            }
            for (int side = 0; side < lasers.Length; side++)
            {
                lasers[side].Freeze();
                dc.DrawGeometry(LaserRibbon[side], null, lasers[side]);
            }
            if (lasers[0].Bounds.IntersectsWith(lasers[1].Bounds))
            {
                var overlap = Geometry.Combine(lasers[0], lasers[1], GeometryCombineMode.Intersect, null);
                dc.DrawGeometry(LaserOverlap, null, overlap);
            }
            foreach (var laser in chart.Lasers)
                if (laser.Points[0].Pulse >= start && laser.Points[0].Pulse < end)
                    DrawLaserMarker(dc, laser, x, y(laser.Points[0].Pulse));
        }

        private static void DrawHold(DrawingContext dc, ButtonNote note, double x, double start, double end,
            Func<double, double> y)
        {
            double laneWidth = KeyAreaWidth / (note.Fx ? 2 : 4);
            double laneX = x + note.Lane * laneWidth;
            double a = Math.Max(start, note.Pulse), b = Math.Min(end, note.Pulse + note.Length);
            if (b <= a) return;
            double inset = note.Fx ? 0 : 1.0;
            dc.DrawRectangle(note.Fx ? FxHold : BtHold, null,
                new Rect(laneX + inset, y(b), laneWidth - 2 * inset, y(a) - y(b)));
        }

        private static void DrawHead(DrawingContext dc, ButtonNote note, double x, double y)
        {
            double laneWidth = KeyAreaWidth / (note.Fx ? 2 : 4);
            double inset = note.Fx ? 0.3 : 0.65;
            dc.DrawRectangle(note.Fx ? FxChip : BtChip, null,
                new Rect(x + note.Lane * laneWidth + inset, y - 0.7, laneWidth - 2 * inset, 1.4));
        }

        private static void DrawTail(DrawingContext dc, ButtonNote note, double x, double y)
        {
            double laneWidth = KeyAreaWidth / (note.Fx ? 2 : 4);
            double inset = note.Fx ? 0 : 1.0;
            dc.DrawRectangle(note.Fx ? FxChip : BtChip, null,
                new Rect(x + note.Lane * laneWidth + inset, y, laneWidth - 2 * inset, 0.8));
        }

        private Geometry LaserGeometry(LaserSection section, double x, int first, int last, double start, double end,
            Func<double, double> y)
        {
            double travel = TrackWidth - RailWidth;
            Func<double, double> project = v => x + RailWidth / 2 + travel * (section.Wide ? 2 * v - 0.5 : v);
            var points = section.Points;
            var geometry = new StreamGeometry { FillRule = FillRule.Nonzero };
            var ribbon = new List<Point>();
            using (var path = geometry.Open())
            {
                for (int i = 0; i < points.Count; i++)
                {
                    var a = points[i];
                    if (a.Before != a.After)
                    {
                        AddRibbon(path, ribbon);
                        if (a.Pulse >= start && a.Pulse < end)
                            AddSlam(path, project(a.Before), project(a.After), y(a.Pulse));
                    }
                    if (i + 1 == points.Count) continue;
                    var b = points[i + 1];
                    double lo = Math.Max(start, a.Pulse), hi = Math.Min(end, b.Pulse);
                    if (hi <= lo) continue;
                    if (ribbon.Count == 0) ribbon.Add(LaserPosition(a, b, lo, project, y));
                    // A straight laser in musical time bends on screen when
                    // the number of beats per measure changes. Sample the exact
                    // intersection without restarting its original curve.
                    for (int m = first; m < last; m++)
                    {
                        double until = equalMeasures ? Math.Min(hi, chart.Measures[m].End) : hi;
                        if (until <= lo) continue;
                        int segments = a.CurveX == a.CurveY ? 1 : Math.Max(12, (int)Math.Ceiling((y(lo) - y(until)) / 4));
                        for (int j = 1; j <= segments; j++)
                            ribbon.Add(LaserPosition(a, b, j == segments ? until : lo + (until - lo) * j / segments, project, y));
                        if (until >= hi) break;
                        lo = until;
                    }
                }
                AddRibbon(path, ribbon);
            }
            geometry.Freeze();
            return geometry;
        }

        private static void DrawLaserMarker(DrawingContext dc, LaserSection section, double x, double y)
        {
            double offset = section.Points[0].Before;
            double px = x + RailWidth / 2 + (TrackWidth - RailWidth) * (section.Wide ? 2 * offset - 0.5 : offset);
            var pen = LaserMarker[section.Side];
            dc.DrawLine(pen, new Point(px - 3.5, y), new Point(px + 3.5, y));
            dc.DrawLine(pen, new Point(px - 3, y + 6), new Point(px, y + 0.5));
            dc.DrawLine(pen, new Point(px, y + 0.5), new Point(px + 3, y + 6));
        }

        private static void AddRibbon(StreamGeometryContext path, List<Point> spine)
        {
            if (spine.Count < 2) return;
            // Offset across the lane so a shallow sweep tapers visually toward a horizontal slam.
            var half = new Vector(RibbonWidth / 2, 0);
            path.BeginFigure(spine[0] - half, true, true);
            for (int i = 1; i < spine.Count; i++)
                path.LineTo(spine[i] - half, true, false);
            for (int i = spine.Count - 1; i >= 0; i--)
                path.LineTo(spine[i] + half, true, false);
            spine.Clear();
        }

        private static void AddSlam(StreamGeometryContext path, double before, double after, double y)
        {
            double left = Math.Min(before, after) - RibbonWidth / 2, right = Math.Max(before, after) + RibbonWidth / 2;
            double top = y - SlamHeight / 2, bottom = y + SlamHeight / 2;
            path.BeginFigure(new Point(left, top), true, true);
            path.LineTo(new Point(right, top), true, false);
            path.LineTo(new Point(right, bottom), true, false);
            path.LineTo(new Point(left, bottom), true, false);
        }

        private static Point LaserPosition(LaserPoint a, LaserPoint b, double pulse, Func<double, double> x,
            Func<double, double> y)
        {
            double t = (pulse - a.Pulse) / (b.Pulse - a.Pulse);
            if (a.CurveX != a.CurveY && t > 0 && t < 1)
            {
                // Invert the quadratic's time coordinate before evaluating its value.
                double lo = 0, hi = 1;
                for (int i = 0; i < 16; i++)
                {
                    double mid = (lo + hi) / 2;
                    if (Quadratic(mid, a.CurveX) < t) lo = mid;
                    else hi = mid;
                }
                t = Quadratic((lo + hi) / 2, a.CurveY);
            }
            return new Point(x(a.After + (b.Before - a.After) * t), y(pulse));
        }

        private static double Quadratic(double t, double middle)
        {
            return 2 * (1 - t) * t * middle + t * t;
        }

        private void Label(DrawingContext dc, string text, double x, double y, Brush color, bool alignRight)
        {
            var formatted = new FormattedText(text, CultureInfo.InvariantCulture, FlowDirection.LeftToRight, Mono, 10, color,
                VisualTreeHelper.GetDpi(this).PixelsPerDip);
            dc.DrawText(formatted, new Point(alignRight ? x - formatted.Width : x, y - formatted.Height / 2));
        }

        private static Brush MakeBrush(string hex)
        {
            var brush = new SolidColorBrush((Color)ColorConverter.ConvertFromString(hex));
            brush.Freeze();
            return brush;
        }

        private static Pen MakePen(string hex, double width)
        {
            var pen = new Pen(MakeBrush(hex), width);
            pen.Freeze();
            return pen;
        }

        private static GradientStop Stop(string hex, double position)
        {
            return new GradientStop((Color)ColorConverter.ConvertFromString(hex), position);
        }

        private static Brush Band(params GradientStop[] stops)
        {
            var brush = new LinearGradientBrush(new GradientStopCollection(stops), new Point(0, 0), new Point(1, 0));
            brush.Freeze();
            return brush;
        }
    }
}
