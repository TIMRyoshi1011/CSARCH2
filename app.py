from flask import Flask, render_template, redirect, url_for

app = Flask(
    __name__,
    template_folder="public",
    static_folder="public",
    static_url_path="/static"
)

@app.route("/")
def home():
    return redirect(url_for("convertion"))

@app.route("/convertion")
def convertion():
    return render_template("index.html", active_page="convertion")

@app.route("/rounding")
def rounding():
    return render_template("index.html", active_page="rounding")

@app.route("/arithmetic")
def arithmetic():
    return render_template("index.html", active_page="arithmetic")


if __name__ == "__main__":
    app.run(debug=True)
