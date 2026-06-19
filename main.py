import sys
import fitz
import io
import threading
import time
from PyQt6.QtWidgets import (QApplication, QHBoxLayout, QMainWindow, QFileDialog,
                             QLabel, QPushButton, QTextEdit, QVBoxLayout, QWidget, 
                             QSpinBox, QScrollArea, QFrame, QLayout, QDialog)
from PyQt6.QtGui import QPixmap, QImage, QPainter, QPen, QBrush, QColor, QFont
from PyQt6.QtCore import Qt, pyqtSignal, QObject, QPoint, QRect, QSize
from PIL import Image, ImageDraw
from pydub import AudioSegment
from pydub.playback import play

class ScoreWindow(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Real-Time Sheet Music")
        self.setMinimumSize(900, 400)
        
        self.main_layout = QVBoxLayout(self)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setStyleSheet("background-color: white;")
        
        self.canvas = QLabel()
        self.canvas.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.scroll_area.setWidget(self.canvas)
        self.main_layout.addWidget(self.scroll_area)
        
        self.PITCH_MAP = {
            "do": 4, "re": 3, "mi": 2, "fa": 1, "sol": 0, "la": -1, "si": -2,
            "DO": -3, "RE": -4, "MI": -5, "FA": -6, "SOL": -7, "LA": -8, "SI": -9
        }

    def update_score(self, text):
        notes = [n for n in text.split() if n in self.PITCH_MAP]
        if not notes:
            self.canvas.setPixmap(QPixmap())
            return
            
        required_width = max(850, 150 + (len(notes) * 50))
        pixmap = QPixmap(required_width, 350)
        pixmap.fill(Qt.GlobalColor.white)
        
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        

        pen = QPen(Qt.GlobalColor.black, 2)
        painter.setPen(pen)
        start_y = 180
        spacing = 12
        for i in range(5):
            y = start_y + (i - 2) * spacing * 2
            painter.drawLine(30, y, required_width - 30, y)

        painter.setFont(QFont("serif", 45))
        painter.drawText(40, start_y + 35, "𝄞")

        x_pos = 140
        for note in notes:
            y_offset = self.PITCH_MAP[note] * spacing
            y_pos = start_y + y_offset

            if self.PITCH_MAP[note] >= 4: 
                painter.drawLine(x_pos - 12, start_y + 4*spacing, x_pos + 12, start_y + 4*spacing)

            painter.setBrush(QBrush(Qt.GlobalColor.black))
            painter.drawEllipse(QPoint(x_pos, y_pos), 9, 7)

            if self.PITCH_MAP[note] > -1: 
                painter.drawLine(x_pos + 9, y_pos, x_pos + 9, y_pos - 45)
            else: # Stem down
                painter.drawLine(x_pos - 9, y_pos, x_pos - 9, y_pos + 45)

            painter.setFont(QFont("Arial", 10, QFont.Weight.Bold))
            painter.drawText(x_pos - 10, start_y + 80, note)
            
            x_pos += 50

        painter.end()
        self.canvas.setPixmap(pixmap)
        self.canvas.setFixedWidth(required_width)

# --- FLOW LAYOUT ENGINE ---
class FlowLayout(QLayout):
    def __init__(self, parent=None, margin=0, spacing=-1):
        super(FlowLayout, self).__init__(parent)
        if parent is not None: self.setContentsMargins(margin, margin, margin, margin)
        self.setSpacing(spacing)
        self.itemList = []

    def addItem(self, item): self.itemList.append(item)
    def count(self): return len(self.itemList)
    def itemAt(self, index): return self.itemList[index] if 0 <= index < len(self.itemList) else None
    def takeAt(self, index): return self.itemList.pop(index) if 0 <= index < len(self.itemList) else None
    def expandingDirections(self): return Qt.Orientations(Qt.Orientation(0))
    def hasHeightForWidth(self): return True
    def heightForWidth(self, width): return self.doLayout(QRect(0, 0, width, 0), True)
    def setGeometry(self, rect): super(FlowLayout, self).setGeometry(rect); self.doLayout(rect, False)
    def sizeHint(self): return self.minimumSize()
    def minimumSize(self):
        size = QSize()
        for item in self.itemList: size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def doLayout(self, rect, testOnly):
        x, y, lineHeight = rect.x(), rect.y(), 0
        for item in self.itemList:
            spaceX, spaceY = self.spacing(), self.spacing()
            nextX = x + item.sizeHint().width() + spaceX
            if nextX - spaceX > rect.right() and lineHeight > 0:
                x, y = rect.x(), y + lineHeight + spaceY
                nextX = x + item.sizeHint().width() + spaceX
                lineHeight = 0
            if not testOnly: item.setGeometry(QRect(QPoint(x, y), item.sizeHint()))
            x, lineHeight = nextX, max(lineHeight, item.sizeHint().height())
        return y + lineHeight - rect.y()

class Signaller(QObject):
    update_image_signal = pyqtSignal(int)

class LearnFlute(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("TrueFlute Pro - English Edition")
        self.setMinimumSize(1100, 750)
        
        self.signaller = Signaller()
        self.signaller.update_image_signal.connect(self.highlight_current_note_image)
        self.is_playing = False
        self.flute_images_labels = []
        self.score_window = None

        self.MAP_NOTES = {
            "do":  [1,1,1,1,1,1,1,1], "do#": [1,1,1,1,1,1,1,0.5], "reb": [1,1,1,1,1,1,1,0.5],
            "re":  [1,1,1,1,1,1,1,0], "re#": [1,1,1,1,1,1,0.5,0], "mib": [1,1,1,1,1,1,0.5,0],
            "mi":  [1,1,1,1,1,1,0,0], "fa":  [1,1,1,1,1,0,0,0],   "fa#": [1,1,1,1,0.5,0,0,0],
            "solb":[1,1,1,1,0.5,0,0,0],"sol": [1,1,1,1,0,0,0,0],  "sol#":[1,1,1,0.5,0,0,0,0],
            "lab": [1,1,1,0.5,0,0,0,0],"la":  [1,1,1,0,0,0,0,0],  "la#": [1,1,0.5,0,0,0,0,0],
            "sib": [1,1,0.5,0,0,0,0,0],"si":  [1,1,0,0,0,0,0,0],  
            "DO":  [1,0,1,0,0,0,0,0],  "DO#": [1,0,1,0.5,0,0,0,0],"REB": [1,0,1,0.5,0,0,0,0],
            "RE":  [0,0,1,0,0,0,0,0],  "RE#": [0,0,1,0.5,0,0,0,0],"MIB": [0,0,1,0.5,0,0,0,0],
            "MI":  [0.5,1,1,1,1,1,0,0],"FA":  [0.5,1,1,1,1,0,0,0],"FA#": [0.5,1,1,1,0.5,0,0,0],
            "SOLB":[0.5,1,1,1,0.5,0,0,0],"SOL": [0.5,1,1,1,0,0,0,0],"SOL#":[0.5,1,1,0.5,0,0,0,0],
            "LAB": [0.5,1,1,0.5,0,0,0,0],"LA":  [0.5,1,1,0,0,0,0,0],"LA#": [0.5,1,0.5,0,0,0,0,0],
            "SIB": [0.5,1,0.5,0,0,0,0,0],"SI":  [0.5,1,1,0,0,1,1,0],"DO2":  [0.5,0,1,0,0,0,0,0],
            "DO#2": [0.5,0,1,0.5,0,0,0,0],"REB2": [0.5,0,1,0.5,0,0,0,0],"RE2":  [0.5,0,0,0,0,0,0,0],
            "RE#2": [0.5,0,0,0.5,0,0,0,0],"MIB2": [0.5,0,0,0.5,0,0,0,0],"MI2":  [0.5,1,0,1,1,0,0,0],
            "FA2":  [0.5,1,0,1,0,0,0,0],"FA#2": [0.5,1,0,0.5,0,0,0,0],"SOL2": [0.5,1,0,0,0,0,0,0],
            "SOL#2":[0.5,0.5,0,0,0,0,0,0],"LA2":  [0.5,0,0,1,0,0,0,0],"LA#2": [0.5,0,0.5,1,0,0,0,0],
            "SI2":  [0.5,0,1,1,0,0,0,0]
        }
        self.init_ui()

    def init_ui(self):
        main_layout = QVBoxLayout()
        menu_superior = QHBoxLayout()
        
        btn_load = QPushButton("📂 Load File")
        btn_load.clicked.connect(self.load_file)
        
        btn_export = QPushButton("🖼 Export Collage")
        btn_export.clicked.connect(self.export_collage)
        
        btn_score = QPushButton("🎼 Show Score")
        btn_score.setStyleSheet("background-color: #5c2d91; color: white; font-weight: bold;")
        btn_score.clicked.connect(self.toggle_score_window)
        
        self.tempo_selector = QSpinBox()
        self.tempo_selector.setRange(40, 300)
        self.tempo_selector.setValue(120)
        self.tempo_selector.setPrefix("Tempo: ")
        
        self.btn_play = QPushButton("▶ Play")
        self.btn_play.clicked.connect(self.play_sequence)
        
        menu_superior.addWidget(btn_load)
        menu_superior.addWidget(btn_export)
        menu_superior.addStretch()
        menu_superior.addWidget(btn_score)
        menu_superior.addWidget(self.tempo_selector)
        menu_superior.addWidget(self.btn_play)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setStyleSheet("background-color: #1a1a1a; border: none;")
        self.flow_widget = QWidget()
        self.flow_layout = FlowLayout(self.flow_widget, spacing=15)
        self.scroll_area.setWidget(self.flow_widget)

        self.text_editor = QTextEdit()
        self.text_editor.setFixedHeight(120)
        self.text_editor.setPlaceholderText("Type notes here (e.g., do re mi)... Press Enter for a rest.")
        self.text_editor.setStyleSheet("background-color: #252525; color: white; font-size: 16px; padding: 10px;")
        self.text_editor.textChanged.connect(self.on_text_changed)

        main_layout.addLayout(menu_superior)
        main_layout.addWidget(self.scroll_area, 1)
        main_layout.addWidget(self.text_editor)

        container = QWidget()
        container.setLayout(main_layout)
        self.setCentralWidget(container)

    def on_text_changed(self):
        self.update_visualization_sequence()
        if self.score_window and self.score_window.isVisible():
            self.score_window.update_score(self.text_editor.toPlainText())

    def toggle_score_window(self):
        if not self.score_window: self.score_window = ScoreWindow(self)
        self.score_window.show()
        self.score_window.update_score(self.text_editor.toPlainText())

    def draw_flute(self, note):
        img = Image.new('RGBA', (180, 500), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        pos = self.MAP_NOTES.get(note, [0]*8)
        body, stroke = (255, 255, 255, 255), (0, 0, 0, 255)
        
        draw.ellipse([10, 80, 40, 110], fill=stroke if pos[0]==1 else body, outline=stroke, width=2)
        if pos[0] == 0.5: draw.chord([10, 80, 40, 110], 0, 180, fill=stroke)
        draw.rectangle([70, 40, 110, 460], fill=body, outline=stroke, width=2)
        for i in range(1, 8):
            y, state = 80 + (i * 45), pos[i]
            if i >= 6:
                c1 = stroke if state == 1 else body
                c2 = stroke if state in [1, 0.5] else body
                draw.ellipse([81, y+6, 89, y+14], fill=c1, outline=stroke, width=1)
                draw.ellipse([91, y+2, 107, y+18], fill=c2, outline=stroke, width=1)
            else:
                c = stroke if state == 1 else body
                draw.ellipse([80, y, 100, y+20], fill=c, outline=stroke, width=2)
                if state == 0.5: draw.chord([80, y, 100, y+20], 0, 180, fill=stroke)
        draw.text((80, 470), note, fill=(255,255,255,255))
        return img

    def update_visualization_sequence(self):
        while self.flow_layout.count():
            item = self.flow_layout.takeAt(0)
            if item.widget(): item.widget().deleteLater()
        self.flute_images_labels = []
        for n in self.text_editor.toPlainText().split():
            if n in self.MAP_NOTES:
                lbl = QLabel()
                buf = io.BytesIO()
                self.draw_flute(n).save(buf, format='PNG')
                lbl.setPixmap(QPixmap.fromImage(QImage.fromData(buf.getvalue())))
                lbl.setFixedSize(180, 500)
                lbl.setStyleSheet("background-color: transparent;")
                self.flow_layout.addWidget(lbl)
                self.flute_images_labels.append(lbl)

    def export_collage(self):
        notes = [n for n in self.text_editor.toPlainText().split() if n in self.MAP_NOTES]
        if not notes: return
        cols = 5
        rows = (len(notes) + cols - 1) // cols
        collage = Image.new('RGBA', (cols * 180, rows * 500), (0, 0, 0, 0))
        for i, n in enumerate(notes):
            collage.paste(self.draw_flute(n), ((i % cols)*180, (i // cols)*500))
        path, _ = QFileDialog.getSaveFileName(self, "Save Collage", "collage.png", "PNG (*.png)")
        if path: collage.save(path, "PNG")

    def load_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open File", "", "Supported (*.txt *.pdf)")
        if path:
            try:
                if path.lower().endswith('.pdf'):
                    with fitz.open(path) as doc:
                        text = "".join(page.get_text() for page in doc)
                else:
                    with open(path, 'r', encoding='utf-8') as f:
                        text = f.read()
                self.text_editor.setPlainText(text)
            except Exception as e:
                print(f"Error loading file: {e}")

    def highlight_current_note_image(self, index):
        for i, lbl in enumerate(self.flute_images_labels):
            lbl.setStyleSheet("border: 3px solid #00ff00; border-radius: 10px; background-color: rgba(0,255,0,30);" if i == index else "background-color: transparent;")
            if i == index: self.scroll_area.ensureWidgetVisible(lbl)

    def play_sequence(self):
        if not self.is_playing:
            self.is_playing, self.btn_play.setText("⏹ Stop")
            threading.Thread(target=self._audio_thread, daemon=True).start()
        else:
            self.is_playing, self.btn_play.setText("▶ Play")

    def _audio_thread(self):
        lines = self.text_editor.toPlainText().split('\n')
        curr = 0
        for line_idx, line in enumerate(lines):
            for n in line.split():
                if not self.is_playing: break
                if n in self.MAP_NOTES:
                    self.signaller.update_image_signal.emit(curr)
                    try: play(AudioSegment.from_wav(f"{n}.wav"))
                    except: time.sleep(60.0 / self.tempo_selector.value())
                    curr += 1
            if line_idx < len(lines)-1:
                self.signaller.update_image_signal.emit(-1)
                time.sleep(60.0 / self.tempo_selector.value())
        self.is_playing, self.btn_play.setText("▶ Play")
        self.signaller.update_image_signal.emit(-1)

if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = LearnFlute()
    win.showMaximized()
    sys.exit(app.exec())