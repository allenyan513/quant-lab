# region imports
from AlgorithmImports import *
from sklearn.svm import SVR
from sklearn.model_selection import GridSearchCV
import joblib
# endregion

class ScikitLeanExampleAlgorithm(QCAlgorithm):


    def initialize(self):
        self.set_start_date(2023, 4, 15)
        self.set_end_date(2025,7,1)
        self.set_cash(100000)
        self.spy = self.add_equity("SPY", Resolution.DAILY).symbol
        training_length = 252*2

        self.set_benchmark("SPY")
        
        self.training_data = RollingWindow(training_length)
        # Warm up the traning dataset to train the model immediately
        history = self.history[TradeBar](self.spy, training_length, Resolution.DAILY)
        for trade_bar in history:
            self.training_data.add(trade_bar)

        if self.object_store.contains_key("sklearn_model"):
            file_name = self.object_store.get_file_path("sklearn_model")
            self.model = joblib.load(file_name)

        else:
            param_grid = {
                'C' : [.05, .1, .5, 1, 5, 10],
                'epsilon' : [0.001, 0.005, 0.01, 0.05, 0.1],
                'gamma': ['auto', 'scale']
            }
            self.model = GridSearchCV(SVR(), param_grid, scoring='neg_mean_squared_error', cv=5)
            

        self.train(self.my_training_method)
        self.train(self.date_rules.every(DayOfWeek.SUNDAY),self.time_rules.at(hour=8, minute=0, second=0),self.my_training_method)
    def get_features_and_labels(self, n_steps=5):
        # Train and predict the return data, which is more normalized and stationary
        training_df = self.pandas_converter.get_data_frame[TradeBar](list(self.training_data)[::-1])
        daily_pct_change = training_df.pct_change().dropna()

        features=[]
        labels=[]
        for i in range(len(daily_pct_change)-n_steps):
            features.append(daily_pct_change.iloc[i:i+n_steps].values.flatten())
            labels.append(daily_pct_change['close'].iloc[i+n_steps])

        features = np.array(features)
        labels = np.array(labels)
        return features, labels

    def my_training_method(self) -> None:
        features,labels = self.get_features_and_labels()

        if isinstance(self.model, GridSearchCV):
            self.model = self.model.fit(features, labels).best_estimator_
        else:
            self.model = self.model.fit(features,labels)
        

    def on_data(self, data: Slice):
        if self.spy in data.bars:
            self.training_data.add(data.bars[self.spy])

        features, _ = self.get_features_and_labels()
        prediction = self.model.predict(features[-1].reshape(1,-1))
        prediction = float(prediction)

        if prediction >0:
            self.set_holdings(self.spy, 1)
        elif prediction < 0:
            self.set_holdings(self.spy, -1)



    def on_end_of_algorithm(self) -> Node:
        model_key = "sklearn_model"
        file_name = self.object_store.get_file_path(model_key)
        joblib.dump(self.model, file_name)
        self.object_store.save(model_key)
